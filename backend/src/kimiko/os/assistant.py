"""Kimiko OS Assistant — Phase 8: Advanced Intelligence.

Features:
  - Multi-monitor awareness (thumbnails for all screens)
  - System context (running processes, CPU/RAM/Disk)
  - Memory bridge (facts + chat history from Kimiko API)
  - Expanded local HTTP bridge for Electron UI
"""

import base64
import hmac
import io
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import httpx
import keyboard
import psutil
import pyperclip
from PIL import Image

from kimiko.config import get_settings
from kimiko.os.automation_executor import AutomationExecutor
from kimiko.os.command_executor import CommandExecutor
from kimiko.os.powershell_executor import (
    DEFAULT_TIMEOUT_SECONDS,
    classify_powershell_risk,
    compute_payload_hash,
    compute_script_hash,
    contains_suspicious_unicode,
    escape_invisible_unicode,
    execute_powershell,
    extract_referenced_python_files,
    is_process_elevated,
    validate_powershell_request,
)
from kimiko.os.screen_context import ScreenContextEngine
from kimiko.tools.os_filesystem import OSFileSystem

try:
    import mss  # type: ignore[import-not-found]
except ImportError:
    mss = None  # type: ignore[assignment]

try:
    import pygetwindow as gw  # type: ignore[import-not-found]
except ImportError:
    gw = None  # type: ignore[assignment]

settings = get_settings()

# ── Security ──
SENSITIVE_PATTERNS = [
    r'(?i)password\s*[:=]\s*\S+',
    r'(?i)secret\s*[:=]\s*\S+',
    r'(?i)api_key\s*[:=]\s*\S+',
    r'\b(?:\d[ -]*?){13,16}\b',
]

# ── Shared State ──
STATE_LOCK = threading.RLock()
STATE = {
    "active_window": "Unknown",
    "clipboard": "",
    "screenshot": None,        # Active monitor full screenshot (base64)
    "monitors": [],            # List of {id, name, width, height, thumbnail}
    "processes": [],           # Top processes [{name, pid, cpu, memory}]
    "resources": {},           # {cpu, ram, disk}
    "screen_details": {},      # {visible_text, ui_elements, active_app}
    "pending_action": None,    # Legacy active action slot (kept in sync with pending_actions)
    "pending_actions": {},     # {action_id: action_dict} multi-action approval queue
    "action_results": {},      # {action_id: {stdout, stderr, success, exit_code}}
    "terminal_history": [],    # List of {command, timestamp, status, result_preview}
    "suggestions": [],         # Proactive suggestions queue
    "thinking": "",            # Live AI thinking/status indicator for popup UI
    "last_response": "",
    "query": None,
    "query_mode": "chat",      # Execution mode for active query (chat | agent | swarm)
    "query_queue": [],         # FIFO queue of {id, query, mode} for concurrent requests
    "session_id": "os-assistant",
}

OS_USER_ID = "00000000-0000-0000-0000-000000000001"

# ── Bridge security ──
# Separate channels prevent the agent from approving its own PowerShell proposals:
# - AGENT_TOKEN: may queue actions & poll results only (blocked from /approval/pending|confirm|deny).
# - UI_TOKEN: held only by the human approval UI (required for /approval/pending|confirm|deny).
BRIDGE_TOKEN = os.environ.get("KIMIKO_OS_BRIDGE_TOKEN") or secrets.token_urlsafe(32)
AGENT_TOKEN = os.environ.get("KIMIKO_OS_AGENT_TOKEN") or ""
UI_TOKEN = os.environ.get("KIMIKO_OS_UI_TOKEN") or ""
ALLOWED_BRIDGE_ORIGINS = {"file://", "null"} | {
    origin.strip()
    for origin in os.environ.get("KIMIKO_OS_ALLOWED_ORIGINS", "").split(",")
    if origin.strip()
}
ALLOWED_BRIDGE_ROOTS = [
    os.path.realpath(p.strip())
    for p in os.environ.get("KIMIKO_OS_ALLOWED_PATHS", "").split(",")
    if p.strip()
] or [os.path.realpath(os.path.expanduser("~")), os.path.realpath(os.getcwd())]


_SENSITIVE_DIR_NAMES = {".ssh", ".aws", ".gnupg", ".kube", ".azure", "gcloud"}
_SENSITIVE_FILE_NAMES = {"id_rsa", "id_ed25519", "id_ecdsa", "credentials", ".netrc"}
_ALLOWED_ENV_TEMPLATES = {".env.example", ".env.template", ".env.sample"}


def _is_sensitive_path(real_path: str) -> bool:
    """Block credential directories and secret files even inside allowed roots."""
    parts = [p.lower() for p in re.split(r"[\\/]+", real_path) if p]
    if any(p in _SENSITIVE_DIR_NAMES for p in parts):
        return True
    if parts:
        name = parts[-1]
        if name in _SENSITIVE_FILE_NAMES:
            return True
        if (name == ".env" or name.startswith(".env.")) and name not in _ALLOWED_ENV_TEMPLATES:
            return True
    return False


def _is_bridge_path_safe(path: str) -> bool:
    """Verify ``path`` resolves inside ``ALLOWED_BRIDGE_ROOTS`` and is not sensitive."""
    if not isinstance(path, str) or not path.strip():
        return False
    resolved = os.path.realpath(path)
    if _is_sensitive_path(resolved):
        return False
    real_path = os.path.normcase(resolved)
    for root in ALLOWED_BRIDGE_ROOTS:
        norm_root = os.path.normcase(root)
        try:
            if os.path.commonpath([real_path, norm_root]) == norm_root:
                return True
        except ValueError:
            continue
    return False


def _get_pending_suggestion():
    with STATE_LOCK:
        for suggestion in reversed(STATE["suggestions"]):
            if suggestion.get("status") == "pending":
                return dict(suggestion)
    return None


def _dismiss_suggestion(suggestion_id=None):
    with STATE_LOCK:
        if suggestion_id:
            for suggestion in STATE["suggestions"]:
                if suggestion.get("id") == suggestion_id and suggestion.get("status") == "pending":
                    suggestion["status"] = "dismissed"
                    suggestion["dismissed_at"] = int(time.time())
                    return suggestion_id
            return None

        for suggestion in reversed(STATE["suggestions"]):
            if suggestion.get("status") == "pending":
                suggestion["status"] = "dismissed"
                suggestion["dismissed_at"] = int(time.time())
                return suggestion.get("id")
        return None


class InsightEngine:
    """Background detector that proposes proactive suggestions from live screen text."""

    def __init__(self, poll_interval=4, cooldown_seconds=45, max_suggestions=20):
        self.poll_interval = poll_interval
        self.cooldown_seconds = cooldown_seconds
        self.max_suggestions = max_suggestions
        self._last_seen = {}
        self._patterns = [
            {
                "kind": "python_traceback",
                "title": "Python Traceback Detected",
                "regex": re.compile(r"Traceback \(most recent call last\):", re.IGNORECASE),
                "message": "I noticed a Python traceback on screen and can help identify the root cause.",
                "suggested_query": "Analyze the traceback on my screen and suggest a fix.",
            },
            {
                "kind": "module_not_found",
                "title": "Missing Python Module",
                "regex": re.compile(r"ModuleNotFoundError:\s*No module named ['\"][^'\"]+['\"]", re.IGNORECASE),
                "message": "A dependency appears to be missing. I can suggest the correct install command.",
                "suggested_query": "Fix the ModuleNotFoundError currently shown on screen.",
            },
            {
                "kind": "assertion_error",
                "title": "Assertion Failure Detected",
                "regex": re.compile(r"AssertionError\b", re.IGNORECASE),
                "message": "A test assertion failed. I can help isolate likely causes and propose a patch.",
                "suggested_query": "Explain the current AssertionError and propose a code fix.",
            },
            {
                "kind": "npm_error",
                "title": "Node Build Error Detected",
                "regex": re.compile(r"\bnpm ERR!\b|\bTypeError:\b|\bReferenceError:\b", re.IGNORECASE),
                "message": "A JavaScript or npm error is visible. I can suggest the next debugging step.",
                "suggested_query": "Analyze the JavaScript/npm error on screen and suggest a fix.",
            },
        ]

    def _enqueue_suggestion(self, pattern, matched_text):
        signature = f"{pattern['kind']}::{matched_text.strip().lower()[:180]}"
        now = time.time()
        last_ts = self._last_seen.get(signature, 0.0)
        if now - last_ts < self.cooldown_seconds:
            return
        self._last_seen[signature] = now

        with STATE_LOCK:
            pending_same_kind = [
                s for s in STATE["suggestions"]
                if s.get("status") == "pending" and s.get("kind") == pattern["kind"]
            ]
            if pending_same_kind:
                return

            suggestion = {
                "id": str(uuid.uuid4())[:8],
                "kind": pattern["kind"],
                "title": pattern["title"],
                "message": pattern["message"],
                "matched_text": matched_text[:240],
                "suggested_query": pattern["suggested_query"],
                "created_at": int(now),
                "status": "pending",
            }
            STATE["suggestions"].append(suggestion)
            STATE["suggestions"] = STATE["suggestions"][-self.max_suggestions:]

    def scan_once(self):
        with STATE_LOCK:
            visible_text = (STATE.get("screen_details", {}) or {}).get("visible_text", "") or ""
            clipboard = STATE.get("clipboard", "") or ""
        candidate = f"{visible_text}\n{clipboard}"
        if not candidate.strip():
            return

        for pattern in self._patterns:
            match = pattern["regex"].search(candidate)
            if match:
                self._enqueue_suggestion(pattern, match.group(0))

    def run_forever(self):
        while True:
            try:
                self.scan_once()
            except Exception as e:
                print(f"Insight loop error: {e}")
            time.sleep(self.poll_interval)


# ═══════════════════════════════════════════════════
#  IMAGE PROCESSOR
# ═══════════════════════════════════════════════════
class ImageProcessor:
    @staticmethod
    def process(sct_img, max_width=None) -> str:
        """Convert mss capture to base64 JPEG."""
        img = Image.frombytes("RGB", sct_img.size, sct_img.bgra, "raw", "BGRX")
        w = max_width or settings.os_screenshot_width
        if img.width > w:
            aspect = img.height / img.width
            img = img.resize((w, int(w * aspect)), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=settings.os_screenshot_quality)
        return base64.b64encode(buf.getvalue()).decode("utf-8")


# ═══════════════════════════════════════════════════
#  SYSTEM CONTEXT COLLECTOR
# ═══════════════════════════════════════════════════
class SystemContext:
    """Collects running processes, resources, and monitor info."""

    @staticmethod
    def get_processes(max_count=10):
        """Get top processes sorted by CPU usage."""
        procs = []
        for proc in psutil.process_iter(['pid', 'name', 'cpu_percent', 'memory_percent']):
            try:
                info = proc.info
                if info['cpu_percent'] is not None and info['name'] not in ('System Idle Process', 'System', ''):
                    procs.append({
                        "pid": info['pid'],
                        "name": info['name'],
                        "cpu": round(info['cpu_percent'], 1),
                        "memory": round(info['memory_percent'] or 0, 1),
                    })
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        procs.sort(key=lambda x: x['cpu'], reverse=True)
        return procs[:max_count]

    @staticmethod
    def get_resources():
        """Get system resource usage."""
        cpu = psutil.cpu_percent(interval=0)
        ram = psutil.virtual_memory()
        disk = psutil.disk_usage('/')
        return {
            "cpu": round(cpu, 1),
            "ram": round(ram.percent, 1),
            "ram_used_gb": round(ram.used / (1024**3), 1),
            "ram_total_gb": round(ram.total / (1024**3), 1),
            "disk": round(disk.percent, 1),
            "disk_used_gb": round(disk.used / (1024**3), 1),
            "disk_total_gb": round(disk.total / (1024**3), 1),
        }

    @staticmethod
    def get_monitors():
        """Get all monitor info with thumbnails."""
        if mss is None:
            return []
        monitors = []
        try:
            with mss.mss() as sct:
                # sct.monitors[0] = virtual combined, [1..N] = individual
                for i, mon in enumerate(sct.monitors):
                    if i == 0:
                        continue  # Skip combined virtual monitor
                    try:
                        img = sct.grab(mon)
                        thumb = ImageProcessor.process(img, max_width=320)
                    except Exception:
                        thumb = None
                    monitors.append({
                        "id": i,
                        "name": f"Display {i}",
                        "width": mon["width"],
                        "height": mon["height"],
                        "left": mon["left"],
                        "top": mon["top"],
                        "thumbnail": thumb,
                    })
        except Exception as e:
            print(f"Monitor scan error: {e}")
        return monitors


# ═══════════════════════════════════════════════════
#  CONTEXT BRIDGE SERVER (HTTP on 127.0.0.1:8001)
# ═══════════════════════════════════════════════════
class ContextServer(BaseHTTPRequestHandler):
    """Local bridge between Python backend and Electron UI."""

    def _origin_allowed(self):
        origin = self.headers.get("Origin")
        return origin is None or origin in ALLOWED_BRIDGE_ORIGINS

    def _is_authorized(self):
        token = self.headers.get("X-Kimiko-Bridge-Token", "")
        if not self._origin_allowed() or not token:
            return False
        candidates = [BRIDGE_TOKEN]
        if AGENT_TOKEN:
            candidates.append(AGENT_TOKEN)
        if UI_TOKEN:
            candidates.append(UI_TOKEN)
        return any(hmac.compare_digest(token, c) for c in candidates if c)

    def _is_ui_authorized(self):
        """Restrict human approval endpoints to UI_TOKEN when separated from AGENT_TOKEN."""
        token = self.headers.get("X-Kimiko-Bridge-Token", "")
        if not self._origin_allowed() or not token:
            return False
        if UI_TOKEN:
            return hmac.compare_digest(token, UI_TOKEN)
        if AGENT_TOKEN and hmac.compare_digest(token, AGENT_TOKEN):
            return False
        return hmac.compare_digest(token, BRIDGE_TOKEN)

    def _send_cors_headers(self):
        # Never reflect an untrusted origin (and never use the wildcard).
        origin = self.headers.get("Origin")
        if origin in ALLOWED_BRIDGE_ORIGINS:
            self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Vary", "Origin")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header(
            "Access-Control-Allow-Headers", "Content-Type, X-Kimiko-Bridge-Token"
        )

    def _json_response(self, data, status=200):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self._send_cors_headers()
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())

    def _queue_action(self, action_type, **details):
        """Create a pending action in the ID-keyed queue with a server-generated secret."""
        action_id = str(uuid.uuid4())[:8]
        entry = {
            "id": action_id,
            "confirm_token": secrets.token_urlsafe(24),
            "type": action_type,
            **details,
            "status": "pending",
        }
        STATE.setdefault("pending_actions", {})[action_id] = entry
        STATE["pending_action"] = entry
        return action_id

    def _resolve_target_action(self, payload):
        """Locate the queued action targeted by ``action_id`` or legacy active slot."""
        action_id = payload.get("action_id")
        queue = STATE.setdefault("pending_actions", {})
        if action_id and action_id in queue:
            return queue[action_id]
        return STATE["pending_action"]

    def _remove_action(self, action_id):
        """Remove a finished action from the queue and promote the next pending item."""
        queue = STATE.setdefault("pending_actions", {})
        queue.pop(action_id, None)
        if STATE["pending_action"] and STATE["pending_action"].get("id") == action_id:
            STATE["pending_action"] = next(iter(queue.values()), None)
        elif STATE["pending_action"] is None and queue:
            STATE["pending_action"] = next(iter(queue.values()), None)

    def _confirmation_valid(self, payload, pending=None):
        if pending is None:
            pending = self._resolve_target_action(payload)
        token = payload.get("confirm_token", "")
        return (
            bool(pending)
            and pending.get("status") == "pending"
            and bool(token)
            and isinstance(token, str)
            and hmac.compare_digest(token, pending.get("confirm_token", ""))
        )

    def do_OPTIONS(self):
        # Preflight requests never include custom headers, so check only the
        # origin here. Actual requests still require the bridge token.
        if not self._origin_allowed():
            return self._json_response({"error": "forbidden origin"}, 403)
        self.send_response(200)
        self._send_cors_headers()
        self.end_headers()

    def do_GET(self):
        if not self._is_authorized():
            return self._json_response({"error": "unauthorized"}, 401)
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/context":
            with STATE_LOCK:
                payload = {
                    "window": STATE["active_window"],
                    "clipboard": STATE["clipboard"][:200],
                    "resources": dict(STATE["resources"]),
                }
            self._json_response(payload)

        elif path == "/context/full":
            with STATE_LOCK:
                payload = {
                    "window": STATE["active_window"],
                    "clipboard": STATE["clipboard"],
                    "resources": dict(STATE["resources"]),
                    "screen": dict(STATE["screen_details"]),
                }
            self._json_response(payload)

        elif path.startswith("/approval/status/"):
            # Non-secret status endpoint safe for AGENT_TOKEN polling (never returns confirm_token).
            action_id = path.split("/")[-1]
            with STATE_LOCK:
                if action_id in STATE["action_results"]:
                    state = "denied" if STATE["action_results"][action_id].get("denied") else "completed"
                elif action_id in STATE.setdefault("pending_actions", {}):
                    state = str(STATE["pending_actions"][action_id].get("status", "pending"))
                elif STATE["pending_action"] and STATE["pending_action"].get("id") == action_id:
                    state = str(STATE["pending_action"].get("status", "pending"))
                else:
                    state = "unknown"
            self._json_response({"action_id": action_id, "status": state})

        elif path.startswith("/approval/result/"):
            action_id = path.split("/")[-1]
            with STATE_LOCK:
                result = STATE["action_results"].get(action_id)
            if result:
                self._json_response(result)
            else:
                self._json_response({"error": "Action result not found"}, 404)

        elif path == "/terminal/history":
            with STATE_LOCK:
                history = list(STATE["terminal_history"])
            self._json_response({"history": history})

        elif path == "/files/list":
            query = parse_qs(parsed.query)
            root = query.get("path", [os.path.expanduser("~")])[0] or os.path.expanduser("~")
            if not _is_bridge_path_safe(root):
                return self._json_response({"error": "Access denied: path outside allowed roots"}, 403)
            try:
                items = []
                for entry in os.scandir(root):
                    items.append({
                        "name": entry.name,
                        "is_dir": entry.is_dir(),
                        "size": entry.stat().st_size if entry.is_file() else 0,
                        "path": entry.path
                    })
                items.sort(key=lambda x: (not x["is_dir"], x["name"].lower()))
                self._json_response({"items": items[:200], "path": root})
            except Exception as e:
                self._json_response({"error": str(e)}, 500)

        elif path == "/files/read":
            query = parse_qs(parsed.query)
            f_path = query.get("path", [""])[0]
            if not _is_bridge_path_safe(f_path):
                return self._json_response({"error": "Access denied: path outside allowed roots"}, 403)
            try:
                if not os.path.exists(f_path):
                    return self._json_response({"error": "File not found"}, 404)
                with open(f_path, encoding='utf-8', errors='replace') as f:
                    content = f.read(10000) # Limit to 10kb
                self._json_response({"content": content, "path": f_path})
            except Exception as e:
                self._json_response({"error": str(e)}, 500)

        elif path == "/system":
            with STATE_LOCK:
                payload = {
                    "monitors": [{k: v for k, v in m.items() if k != "thumbnail"} for m in STATE["monitors"]],
                    "processes": list(STATE["processes"]),
                    "resources": dict(STATE["resources"]),
                    "active_window": STATE["active_window"],
                }
            self._json_response(payload)

        elif path == "/monitors":
            # Returns monitors WITH thumbnails
            with STATE_LOCK:
                monitors = list(STATE["monitors"])
            self._json_response({"monitors": monitors})

        elif path == "/memories":
            # Proxy to Kimiko API for stored facts
            try:
                host = "127.0.0.1" if settings.api_host == "0.0.0.0" else settings.api_host
                api_url = f"http://{host}:{settings.api_port}/v1/memory/facts"
                headers = {"X-API-Key": settings.api_secret_key}
                with httpx.Client(timeout=10.0) as client:
                    resp = client.get(api_url, params={"user_id": OS_USER_ID}, headers=headers)
                    if resp.status_code == 200:
                        self._json_response(resp.json())
                    else:
                        self._json_response({"facts": [], "error": f"API {resp.status_code}"})
            except Exception as e:
                self._json_response({"facts": [], "error": str(e)})

        elif path == "/history":
            with STATE_LOCK:
                history = list(STATE["terminal_history"])
            self._json_response({"history": history})

        elif path == "/approval/pending":
            if not self._is_ui_authorized():
                return self._json_response({"error": "ui approval token required"}, 403)
            with STATE_LOCK:
                pending = STATE["pending_action"]
            self._json_response({"pending": pending})

        elif path == "/approval/queue":
            if not self._is_ui_authorized():
                return self._json_response({"error": "ui approval token required"}, 403)
            with STATE_LOCK:
                actions = list(STATE.setdefault("pending_actions", {}).values())
            self._json_response({"actions": actions})

        elif path == "/suggestions/pending":
            self._json_response({"pending": _get_pending_suggestion()})

        elif path == "/thinking":
            with STATE_LOCK:
                thinking = str(STATE.get("thinking", ""))
            self._json_response({"thinking": thinking})

        else:
            self._json_response({"error": "not found"}, 404)

    def do_POST(self):
        if not self._is_authorized():
            return self._json_response({"error": "unauthorized"}, 401)
        try:
            content_length = int(self.headers.get("Content-Length", 0))
        except (TypeError, ValueError):
            return self._json_response({"error": "Invalid Content-Length"}, 400)
        if content_length < 0 or content_length > 10 * 1024 * 1024:
            return self._json_response({"error": "Invalid Content-Length"}, 400)
        post_data = self.rfile.read(content_length) if content_length > 0 else b"{}"
        try:
            payload = json.loads(post_data) if post_data else {}
        except (json.JSONDecodeError, UnicodeDecodeError):
            return self._json_response({"error": "Invalid JSON body"}, 400)
        if not isinstance(payload, dict):
            return self._json_response({"error": "JSON body must be an object"}, 400)

        if self.path == "/query":
            q = payload.get("query")
            raw_mode = str(payload.get("mode") or "chat").lower()
            mode = raw_mode if raw_mode in ("chat", "agent", "swarm") else "chat"
            with STATE_LOCK:
                STATE["last_response"] = ""
                STATE["thinking"] = f"Queued ({mode})…"
                STATE["query_mode"] = mode
                STATE["query"] = q
            timeout = 180 if mode == "swarm" else 120
            start = time.time()
            while time.time() - start < timeout:
                with STATE_LOCK:
                    resp_text = STATE["last_response"]
                if resp_text:
                    break
                time.sleep(0.5)
            with STATE_LOCK:
                resp_text = STATE["last_response"] or "Timeout waiting for Kimiko."
                STATE["thinking"] = ""
            self._json_response({"response": resp_text, "mode": mode})

        elif self.path == "/voice/transcribe":
            raw_audio = payload.get("audio_base64")
            mime_type = str(payload.get("mime_type") or "audio/webm").split(";", 1)[0].strip()
            if not isinstance(raw_audio, str) or not raw_audio.strip():
                return self._json_response({"error": "Missing audio_base64"}, 400)
            if not mime_type.startswith("audio/"):
                mime_type = "audio/webm"
            b64_data = raw_audio.split(",", 1)[1] if "," in raw_audio else raw_audio
            try:
                audio_bytes = base64.b64decode(b64_data, validate=True)
            except Exception:
                return self._json_response({"error": "Invalid base64 audio payload"}, 400)
            if not audio_bytes:
                return self._json_response({"error": "Empty audio payload"}, 400)
            cur_settings = get_settings()
            if len(audio_bytes) > cur_settings.audio_max_upload_bytes:
                return self._json_response({"error": "Audio payload too large"}, 413)
            with STATE_LOCK:
                STATE["thinking"] = "Transcribing voice with Whisper…"
            try:
                host = "127.0.0.1" if cur_settings.api_host == "0.0.0.0" else cur_settings.api_host
                api_url = f"http://{host}:{cur_settings.api_port}/v1/audio/transcribe"
                headers = {"X-API-Key": cur_settings.api_secret_key}
                ext = mime_type.split("/", 1)[1] if "/" in mime_type else "webm"
                files = {"file": (f"voice.{ext}", audio_bytes, mime_type)}
                with httpx.Client(timeout=60.0) as client:
                    resp = client.post(api_url, files=files, headers=headers)
                if resp.status_code == 200:
                    self._json_response(resp.json())
                else:
                    self._json_response(
                        {"error": f"Transcription API {resp.status_code}: {resp.text[:200]}"},
                        resp.status_code,
                    )
            except Exception as exc:
                self._json_response({"error": str(exc)}, 502)
            finally:
                with STATE_LOCK:
                    STATE["thinking"] = ""

        elif self.path == "/terminal/run":
            cmd = payload.get("command")
            cwd = payload.get("cwd")
            if not cmd:
                return self._json_response({"error": "No command"}, 400)
            if cwd is not None:
                if not isinstance(cwd, str) or not cwd.strip():
                    return self._json_response({"error": "Invalid cwd"}, 400)
                if not _is_bridge_path_safe(cwd):
                    return self._json_response({"error": "Access denied: cwd outside allowed roots"}, 403)

            # Logic: If it's safe (whitelisted), we can decide to run it immediately or ask.
            # For now, let's ASK for everything to be ultra-safe.
            with STATE_LOCK:
                action_id = self._queue_action("terminal", command=cmd, cwd=cwd)
            self._json_response({"action_id": action_id, "status": "pending"})

        elif self.path == "/files/write":
            f_path = payload.get("path")
            content = payload.get("content")
            if not isinstance(f_path, str) or not f_path.strip() or not isinstance(content, str):
                return self._json_response({"error": "Invalid path or content"}, 400)
            if not _is_bridge_path_safe(f_path):
                return self._json_response({"error": "Access denied: path outside allowed roots"}, 403)
            with STATE_LOCK:
                action_id = self._queue_action("file_write", path=f_path, content=content)
            self._json_response({"action_id": action_id, "status": "pending"})

        elif self.path == "/powershell/run":
            cur_settings = get_settings()
            if not cur_settings.os_enable_powershell:
                return self._json_response(
                    {"error": "PowerShell execution is disabled (set KIMIKO_OS_ENABLE_POWERSHELL=true)"},
                    403,
                )
            script = payload.get("script")
            cwd = payload.get("cwd")
            reason = str(payload.get("reason") or "")
            raw_timeout = payload.get("timeout", DEFAULT_TIMEOUT_SECONDS)
            mode = payload.get("mode", "background")

            try:
                effective_timeout, effective_mode = validate_powershell_request(
                    script,
                    timeout=raw_timeout,
                    mode=mode,
                    max_timeout=cur_settings.os_powershell_timeout,
                )
            except ValueError as exc:
                return self._json_response({"error": str(exc)}, 400)

            if cwd is not None:
                if not isinstance(cwd, str) or not cwd.strip():
                    return self._json_response({"error": "Invalid cwd"}, 400)
                if not _is_bridge_path_safe(cwd):
                    return self._json_response({"error": "Access denied: cwd outside allowed roots"}, 403)

            ref_files = extract_referenced_python_files(script, cwd=cwd)
            ref_hashes = {r["path"]: r["sha256"] for r in ref_files}
            risk_level = classify_powershell_risk(script)
            script_hash = compute_script_hash(script)
            payload_hash = compute_payload_hash(
                script, cwd, effective_timeout, effective_mode, ref_hashes
            )
            suspicious_unicode = contains_suspicious_unicode(script) or contains_suspicious_unicode(reason)

            with STATE_LOCK:
                action_id = self._queue_action(
                    "powershell",
                    script=script,
                    script_display=escape_invisible_unicode(script),
                    script_hash=script_hash,
                    payload_hash=payload_hash,
                    cwd=cwd,
                    timeout=effective_timeout,
                    mode=effective_mode,
                    reason=reason,
                    reason_display=escape_invisible_unicode(reason),
                    reason_label="Model-written (untrusted — not evidence of safety)",
                    suspicious_unicode=suspicious_unicode,
                    risk_level=risk_level,
                    referenced_files=ref_files,
                    referenced_file_hashes=ref_hashes,
                    created_at=time.time(),
                )
            # Never return confirm_token to the caller that queued the action.
            self._json_response({
                "action_id": action_id,
                "status": "pending",
                "payload_hash": payload_hash,
                "script_hash": script_hash,
                "risk_level": risk_level,
            })

        elif self.path == "/automation/run":
            action = payload.get("action")
            params = payload.get("params", {})
            with STATE_LOCK:
                action_id = self._queue_action("automation", action=action, params=params)
            self._json_response({"action_id": action_id, "status": "pending"})

        elif self.path == "/approval/confirm":
            if not self._is_ui_authorized():
                return self._json_response({"error": "ui approval token required"}, 403)
            with STATE_LOCK:
                pending = self._resolve_target_action(payload)
                if pending and pending.get("status") == "executing":
                    return self._json_response({"error": "Action already executing"}, 409)
                if not self._confirmation_valid(payload, pending=pending):
                    return self._json_response({"error": "Invalid confirmation token"}, 400)
                if pending["type"] == "powershell":
                    supplied_hash = payload.get("payload_hash", "")
                    if not supplied_hash or not hmac.compare_digest(
                        str(supplied_hash), pending.get("payload_hash", "")
                    ):
                        return self._json_response({"error": "Payload hash mismatch"}, 400)

                # Atomic single-use transition prevents double-click / replay races.
                pending["status"] = "executing"
                action = dict(pending)
            action_id = action["id"]
            result_data = None

            if action["type"] == "terminal":
                exec_kwargs = {"path_validator": _is_bridge_path_safe}
                if action.get("cwd"):
                    exec_kwargs["cwd"] = action["cwd"]
                try:
                    result = CommandExecutor.execute(action["command"], **exec_kwargs)
                except TypeError:
                    # Backwards compatibility for callers/fakes accepting only (command, cwd?)
                    fallback_kwargs = {"cwd": action["cwd"]} if action.get("cwd") else {}
                    result = CommandExecutor.execute(action["command"], **fallback_kwargs)
                result_data = {
                    "stdout": result.get("stdout", ""),
                    "stderr": result.get("stderr", ""),
                    "success": result.get("success", False),
                    "exit_code": result.get("exit_code", 0)
                }
                with STATE_LOCK:
                    STATE["action_results"][action_id] = result_data
                    STATE["terminal_history"].append({
                        "command": action["command"],
                        "timestamp": int(time.time()),
                        "status": "success" if result_data["success"] else "error",
                        "result_preview": (result_data["stdout"] or result_data["stderr"])[:100]
                    })
                    self._remove_action(action_id)
                self._json_response({"success": True, "result": result})

            elif action["type"] == "powershell":
                try:
                    result = execute_powershell(
                        action["script"],
                        cwd=action.get("cwd"),
                        timeout=action.get("timeout", DEFAULT_TIMEOUT_SECONDS),
                        mode=action.get("mode", "background"),
                        expected_file_hashes=action.get("referenced_file_hashes"),
                        max_timeout=get_settings().os_powershell_timeout,
                    )
                except ValueError as exc:
                    result = {
                        "success": False,
                        "stdout": "",
                        "stderr": str(exc),
                        "exit_code": -1,
                        "timed_out": False,
                        "duration_ms": 0.0,
                    }
                result_data = {
                    **result,
                    "script_hash": action.get("script_hash"),
                    "payload_hash": action.get("payload_hash"),
                    "risk_level": action.get("risk_level"),
                    "mode": action.get("mode"),
                }
                with STATE_LOCK:
                    STATE["action_results"][action_id] = result_data
                    STATE["terminal_history"].append({
                        "command": f"[ps1:{action.get('risk_level')}] {action['script'][:80]}",
                        "script_hash": action.get("script_hash"),
                        "payload_hash": action.get("payload_hash"),
                        "timestamp": int(time.time()),
                        "status": "success" if result_data["success"] else "error",
                        "result_preview": (result_data.get("stdout") or result_data.get("stderr") or "")[:100],
                    })
                    self._remove_action(action_id)
                self._json_response({"success": result_data["success"], "result": result_data})

            elif action["type"] == "file_write":
                success = OSFileSystem.write_file(action["path"], action["content"])
                result_data = {"success": success}
                with STATE_LOCK:
                    STATE["action_results"][action_id] = result_data
                    self._remove_action(action_id)
                self._json_response({"success": success})

            elif action["type"] == "automation":
                executor = AutomationExecutor()
                result = executor.execute(action["action"], action["params"])
                result_data = {"result": result, "success": "Error" not in result}
                with STATE_LOCK:
                    STATE["action_results"][action_id] = result_data
                    self._remove_action(action_id)
                self._json_response({"success": True, "result": result})

        elif self.path == "/approval/deny":
            if not self._is_ui_authorized():
                return self._json_response({"error": "ui approval token required"}, 403)
            with STATE_LOCK:
                pending = self._resolve_target_action(payload)
                if not self._confirmation_valid(payload, pending=pending):
                    return self._json_response({"error": "Invalid confirmation token"}, 400)
                if pending:
                    STATE["action_results"][pending["id"]] = {"denied": True, "success": False}
                    self._remove_action(pending["id"])
            self._json_response({"success": True})

        elif self.path == "/suggestions/dismiss":
            dismissed_id = _dismiss_suggestion(payload.get("suggestion_id"))
            if not dismissed_id:
                return self._json_response({"success": False, "error": "No pending suggestion found."}, 404)
            self._json_response({"success": True, "dismissed_id": dismissed_id})

    def log_message(self, format, *args):
        return


# ═══════════════════════════════════════════════════
#  HOTKEY MANAGER (Core Logic)
# ═══════════════════════════════════════════════════
class HotkeyManager:
    def __init__(self):
        self.electron_path = self._get_electron_path()
        host = "127.0.0.1" if settings.api_host == "0.0.0.0" else settings.api_host
        self.api_url = f"http://{host}:{settings.api_port}/v1/chat"
        self.api_key = settings.api_secret_key
        self.ui_process = None
        self.insight_engine = InsightEngine()

    def _get_electron_path(self):
        base = os.path.dirname(__file__)
        path = os.path.join(base, "ui-electron", "node_modules", ".bin", "electron")
        if os.name == 'nt':
            path += ".cmd"
        return path if os.path.exists(path) else "electron"

    # ── Context Capture ──
    def capture_context(self):
        """Capture active window, clipboard, and screenshots/context of all monitors."""
        if gw is not None:
            try:
                win = gw.getActiveWindow()
                active_window = win.title if win else "Unknown"
            except Exception:
                active_window = "Unknown"
        else:
            active_window = "Unknown"

        clip = pyperclip.paste()
        for p in SENSITIVE_PATTERNS:
            clip = re.sub(p, "[REDACTED]", clip)
        with STATE_LOCK:
            STATE["active_window"] = active_window
            STATE["clipboard"] = clip

        try:
            with mss.mss() as sct:
                # 1. Capture all monitors (thumbnails)
                monitors_data = []
                for i, mon in enumerate(sct.monitors):
                    if i == 0:
                        continue
                    img = sct.grab(mon)
                    monitors_data.append({
                        "id": i,
                        "name": f"Display {i}",
                        "width": mon["width"],
                        "height": mon["height"],
                        "thumbnail": ImageProcessor.process(img, max_width=320)
                    })

                # 2. Primary Monitor Full Screenshot (for LLM)
                primary_img = sct.grab(sct.monitors[1])
                screenshot = ImageProcessor.process(primary_img)

                # 3. OCR & UI Tree (Primary Monitor)
                pil_img = Image.frombytes("RGB", primary_img.size, primary_img.bgra, "raw", "BGRX")
                try:
                    visible_text = ScreenContextEngine.extract_text_pil(pil_img)
                except Exception:
                    visible_text = "[OCR Failed]"

                ui_elements = ScreenContextEngine.get_ui_elements()
                with STATE_LOCK:
                    STATE["monitors"] = monitors_data
                    STATE["screenshot"] = screenshot
                    STATE["screen_details"]["visible_text"] = visible_text
                    STATE["screen_details"]["ui_elements"] = ui_elements
                    STATE["screen_details"]["active_app"] = active_window

        except Exception as e:
            print(f"Capture Error: {e}")
            with STATE_LOCK:
                STATE["screenshot"] = None

    def _refresh_live_screen_details(self):
        """Lightweight refresh for proactive insight scanning."""
        try:
            win = gw.getActiveWindow()
            if win:
                with STATE_LOCK:
                    STATE["active_window"] = win.title
        except Exception:
            pass

        try:
            with mss.mss() as sct:
                if len(sct.monitors) < 2:
                    return
                primary_img = sct.grab(sct.monitors[1])
                pil_img = Image.frombytes("RGB", primary_img.size, primary_img.bgra, "raw", "BGRX")
                visible_text = ScreenContextEngine.extract_text_pil(pil_img)
                with STATE_LOCK:
                    STATE["screen_details"]["visible_text"] = visible_text
                    STATE["screen_details"]["active_app"] = STATE["active_window"]
        except Exception:
            pass

    # ── System Context Loop ──
    def _system_context_loop(self):
        """Background thread: polls system state every 3 seconds."""
        # Initial CPU measurement (first call always returns 0)
        psutil.cpu_percent(interval=0)
        tick = 0
        while True:
            try:
                procs = SystemContext.get_processes(max_count=10)
                resources = SystemContext.get_resources()
                monitors = SystemContext.get_monitors()
                with STATE_LOCK:
                    STATE["processes"] = procs
                    STATE["resources"] = resources
                    STATE["monitors"] = monitors
                tick += 1
                if tick % 2 == 0:
                    self._refresh_live_screen_details()
            except Exception as e:
                print(f"Context loop error: {e}")
            time.sleep(3)

    # ── Kimiko API Call ──
    def call_kimiko(self, query, mode: str = "chat"):
        normalized_mode = mode if mode in ("chat", "agent", "swarm") else "chat"
        api_base = self.api_url.removesuffix("/chat")
        if normalized_mode == "agent":
            target_url = f"{api_base}/agent/run"
        elif normalized_mode == "swarm":
            target_url = f"{api_base}/agent/swarm/run"
        else:
            target_url = self.api_url

        print(f"DEBUG: Calling Kimiko API ({normalized_mode}) at {target_url}")
        with STATE_LOCK:
            active_window = STATE["active_window"]
            clipboard = STATE["clipboard"]
            screenshot = STATE["screenshot"]
            session_id = STATE["session_id"]
            resources = dict(STATE["resources"])
            monitor_count = len(STATE["monitors"])
            STATE["thinking"] = (
                "Planning multi-agent swarm…"
                if normalized_mode == "swarm"
                else "Running agent reasoning…"
                if normalized_mode == "agent"
                else "Thinking…"
            )

        context_prompt = f"Context: {active_window} | Clipboard: {clipboard}\n\nQuery: {query}"
        images = [screenshot] if screenshot else []
        if normalized_mode in ("agent", "swarm"):
            payload = {
                "goal": context_prompt,
                "images": images,
                "user_id": OS_USER_ID,
                "session_id": session_id,
                "max_steps": 4 if normalized_mode == "swarm" else 5,
            }
            if normalized_mode == "swarm":
                payload["max_subtasks"] = 5
                payload["verify"] = True
        else:
            payload = {
                "message": context_prompt,
                "model": settings.os_model,
                "images": images,
                "user_id": OS_USER_ID,
                "session_id": session_id,
                "metadata": {
                    "active_window": active_window,
                    "resource_usage": resources,
                    "monitor_count": monitor_count,
                },
            }
        headers = {"X-API-Key": self.api_key}
        timeout = 180.0 if normalized_mode == "swarm" else 120.0

        try:
            with httpx.Client(timeout=timeout) as client:
                resp = client.post(target_url, json=payload, headers=headers)
                print(f"DEBUG: API Response Code: {resp.status_code}")
                if resp.status_code == 200:
                    data = resp.json()
                    if normalized_mode in ("agent", "swarm"):
                        content = data.get("answer") or "No content returned."
                    else:
                        msg = data.get("message", {})
                        content = msg.get("content", "No content returned.")
                    with STATE_LOCK:
                        STATE["last_response"] = content
                else:
                    print(f"DEBUG: API Error: {resp.text[:200]}")
                    with STATE_LOCK:
                        STATE["last_response"] = f"Error {resp.status_code}: {resp.text[:100]}..."
        except Exception as e:
            print(f"DEBUG: Connection Error: {e}")
            with STATE_LOCK:
                STATE["last_response"] = f"Connection Error: {str(e)}"
        finally:
            with STATE_LOCK:
                STATE["thinking"] = ""

    # ── Trigger (Hotkey Pressed) ──
    def trigger(self):
        print("Summoning Kimiko...")

        # Kill previous UI if running
        if self.ui_process and self.ui_process.poll() is None:
            try:
                self.ui_process.terminate()
                self.ui_process.wait(timeout=2)
            except Exception:
                try:
                    self.ui_process.kill()
                except Exception:
                    pass

        self.capture_context()
        ui_path = os.path.join(os.path.dirname(__file__), "ui-electron")
        ui_env = os.environ.copy()
        ui_env.pop("KIMIKO_OS_AGENT_TOKEN", None)
        ui_env["KIMIKO_OS_BRIDGE_TOKEN"] = UI_TOKEN or BRIDGE_TOKEN
        self.ui_process = subprocess.Popen(
            [self.electron_path, "."],
            cwd=ui_path,
            env=ui_env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    # ── Query Watcher ──
    def watch_queries(self):
        while True:
            q = None
            mode = "chat"
            with STATE_LOCK:
                queue = STATE.setdefault("query_queue", [])
                if queue:
                    item = queue.pop(0)
                    if isinstance(item, dict):
                        q = item.get("query")
                        mode = str(item.get("mode") or "chat")
                    else:
                        q = item
                elif STATE["query"]:
                    q = STATE["query"]
                    mode = str(STATE.get("query_mode") or "chat")
                    STATE["query"] = None
                    STATE["query_mode"] = "chat"
            if q:
                self.call_kimiko(q, mode=mode)
            time.sleep(0.5)

    # ── Main Entry ──
    def start(self):
        if is_process_elevated():
            print("❌ Refusing to start OS Bridge with elevated (Administrator/root) privileges.")
            sys.exit(1)
        # 1. Singleton via port lock
        try:
            server = ThreadingHTTPServer(("127.0.0.1", 8001), ContextServer)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            print("✔ Context Bridge active on 127.0.0.1:8001")
        except OSError:
            print("❌ Another Kimiko OS Assistant is already running.")
            sys.exit(1)
        except Exception as e:
            print(f"❌ Server Error: {e}")
            sys.exit(1)

        # 2. Start system context loop
        threading.Thread(target=self._system_context_loop, daemon=True).start()
        print("✔ System context monitor active")

        # 3. Start query watcher
        threading.Thread(target=self.watch_queries, daemon=True).start()

        # 4. Start proactive insight engine
        threading.Thread(target=self.insight_engine.run_forever, daemon=True).start()
        print("Proactive insight engine active")

        print("\n╔══════════════════════════════════════════════════╗")
        print("║ 🚀 Kimiko OS Assistant (Phase 8) Active          ║")
        print("╚══════════════════════════════════════════════════╝")
        print(f"Hotkey: {settings.os_hotkey}")
        print("Monitors detected: polling...")
        keyboard.add_hotkey(settings.os_hotkey, self.trigger)

        try:
            keyboard.wait()
        except KeyboardInterrupt:
            print("\n👋 Stopping Kimiko OS Assistant...")
            if self.ui_process:
                self.ui_process.terminate()


if __name__ == "__main__":
    HotkeyManager().start()
