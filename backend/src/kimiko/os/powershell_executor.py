"""Approval-gated PowerShell execution engine with AST risk classification,
payload binding, referenced-script verification, and Windows Job Object cleanup.

Security boundary notes (see windows_powershell_control_spec.md):
- The real boundary is the separate approval channel (AGENT_TOKEN vs UI_TOKEN)
  and running the bridge non-elevated (ideally a dedicated low-privilege user).
- Risk badges are a reviewer convenience; non-allowlisted scripts default to 'high'.
"""

from __future__ import annotations

import base64
import ctypes
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Literal

PowerShellMode = Literal["background", "gui"]
RiskLevel = Literal["low", "high"]

MAX_SCRIPT_CHARS = 10_000
DEFAULT_TIMEOUT_SECONDS = 120
MAX_TIMEOUT_SECONDS = 300
MAX_REFERENCED_PREVIEW_BYTES = 64 * 1024

# Strict allowlist for standalone read-only cmdlets (AST parser only).
LOW_RISK_CMDLETS = frozenset({
    "get-date",
    "get-location",
    "get-childitem",
    "get-item",
    "get-content",
    "get-command",
    "test-path",
    "select-object",
    "measure-object",
    "format-table",
    "format-list",
    "out-string",
    "write-output",
    "resolve-path",
})

# Invisible / bidirectional Unicode characters used in prompt-injection / trojan-source attacks.
_SUSPICIOUS_UNICODE_RE = re.compile(
    r"[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180e"
    r"\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\ufff9-\ufffb]"
)

_BLENDER_PY_RE = re.compile(
    r"(?:--python|-P)\s+(?:\"([^\"]+\.py)\"|'([^']+\.py)'|([^\s;|&]+\.py))",
    re.IGNORECASE,
)


def is_process_elevated() -> bool:
    """Return True if the current process runs as Administrator (Windows) or root (POSIX)."""
    if os.name == "nt":
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False
    return hasattr(os, "geteuid") and os.geteuid() == 0


def compute_script_hash(script: str) -> str:
    """Compute SHA-256 hex digest of the exact PowerShell script text."""
    return hashlib.sha256(script.encode("utf-8")).hexdigest()


def compute_payload_hash(
    script: str,
    cwd: str | None,
    timeout: int,
    mode: PowerShellMode,
    referenced_file_hashes: dict[str, str] | None = None,
) -> str:
    """Compute canonical SHA-256 digest binding approval to the exact execution payload."""
    canonical = json.dumps(
        {
            "script": script,
            "cwd": cwd or "",
            "timeout": timeout,
            "mode": mode,
            "referenced_files": dict(sorted((referenced_file_hashes or {}).items())),
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def contains_suspicious_unicode(text: str) -> bool:
    """Return True if text contains invisible or bidirectional Unicode control characters."""
    return bool(_SUSPICIOUS_UNICODE_RE.search(text or ""))


def escape_invisible_unicode(text: str) -> str:
    """Visibly escape invisible and bidirectional Unicode control characters."""
    if not text:
        return ""
    return _SUSPICIOUS_UNICODE_RE.sub(lambda m: f"[U+{ord(m.group(0)):04X}]", text)


def validate_powershell_request(
    script: str,
    timeout: int | None = None,
    mode: str = "background",
    max_timeout: int = MAX_TIMEOUT_SECONDS,
) -> tuple[int, PowerShellMode]:
    """Validate script length cap, timeout bounds, and execution mode."""
    if not isinstance(script, str) or not script.strip():
        raise ValueError("PowerShell script must be a non-empty string.")
    if len(script) > MAX_SCRIPT_CHARS:
        raise ValueError(
            f"PowerShell script exceeds {MAX_SCRIPT_CHARS} character limit "
            f"(got {len(script)} chars; UTF-16LE Base64 expands ~2.7x)."
        )
    effective_timeout = DEFAULT_TIMEOUT_SECONDS if timeout is None else int(timeout)
    if effective_timeout < 1 or effective_timeout > max_timeout:
        raise ValueError(
            f"timeout must be between 1 and {max_timeout} seconds (got {effective_timeout})."
        )
    if mode not in ("background", "gui"):
        raise ValueError(f"mode must be 'background' or 'gui' (got {mode!r}).")
    return effective_timeout, mode  # type: ignore[return-value]


def wrap_powershell_script(script: str) -> str:
    """Wrap script with strict errors, silenced progress stream, UTF-8, and $LASTEXITCODE."""
    return (
        "$ErrorActionPreference = 'Stop'\n"
        "$ProgressPreference = 'SilentlyContinue'\n"
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8\n"
        "$OutputEncoding = [System.Text.Encoding]::UTF8\n"
        f"{script}\n"
        "if ($null -ne $LASTEXITCODE) { exit $LASTEXITCODE }\n"
    )


def encode_powershell_command(wrapped_script: str) -> str:
    """Encode a PowerShell script as UTF-16LE Base64 for -EncodedCommand."""
    return base64.b64encode(wrapped_script.encode("utf-16-le")).decode("ascii")


def get_powershell_executable() -> str | None:
    """Prefer PowerShell 7 (pwsh) and fall back to Windows PowerShell."""
    return shutil.which("pwsh") or shutil.which("powershell")


def find_blender_executable() -> str | None:
    """Resolve full path to blender.exe across PATH, Program Files, and registry."""
    found = shutil.which("blender") or shutil.which("blender.exe")
    if found:
        return found

    if os.name == "nt":
        for env_key in ("ProgramFiles", "ProgramFiles(x86)"):
            root = os.environ.get(env_key)
            if not root:
                continue
            bf_dir = Path(root) / "Blender Foundation"
            if bf_dir.is_dir():
                matches = sorted(bf_dir.glob("Blender */blender.exe"), reverse=True)
                if matches:
                    return str(matches[0])
        try:
            import winreg

            for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                subkey = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
                with winreg.OpenKey(hive, subkey) as key:
                    for i in range(winreg.QueryInfoKey(key)[0]):
                        try:
                            name = winreg.EnumKey(key, i)
                            with winreg.OpenKey(key, name) as entry:
                                display, _ = winreg.QueryValueEx(entry, "DisplayName")
                                if "blender" in str(display).lower():
                                    loc, _ = winreg.QueryValueEx(entry, "InstallLocation")
                                    candidate = Path(str(loc)) / "blender.exe"
                                    if candidate.is_file():
                                        return str(candidate)
                        except OSError:
                            continue
        except Exception:
            pass
    return None


def format_winget_install_command(package_id: str) -> str:
    """Build a non-interactive, exact winget install command."""
    return (
        f"winget install --id {package_id} "
        "--exact --accept-source-agreements --accept-package-agreements --disable-interactivity"
    )


def extract_referenced_python_files(script: str, cwd: str | None = None) -> list[dict[str, Any]]:
    """Find referenced .py scripts (e.g., blender --python file.py) with preview & SHA-256."""
    base = Path(cwd) if cwd else Path.cwd()
    seen: set[str] = set()
    refs: list[dict[str, Any]] = []
    for match in _BLENDER_PY_RE.finditer(script):
        raw_path = match.group(1) or match.group(2) or match.group(3)
        if not raw_path:
            continue
        resolved = Path(raw_path)
        if not resolved.is_absolute():
            resolved = base / resolved
        resolved_str = str(resolved.resolve())
        if resolved_str in seen:
            continue
        seen.add(resolved_str)
        if resolved.is_file():
            raw_bytes = resolved.read_bytes()
            sha = hashlib.sha256(raw_bytes).hexdigest()
            preview = raw_bytes[:MAX_REFERENCED_PREVIEW_BYTES].decode("utf-8", errors="replace")
            if len(raw_bytes) > MAX_REFERENCED_PREVIEW_BYTES:
                preview += "\n... [truncated]"
            refs.append({
                "path": resolved_str,
                "sha256": sha,
                "exists": True,
                "content_preview": preview,
            })
        else:
            refs.append({
                "path": resolved_str,
                "sha256": "MISSING",
                "exists": False,
                "content_preview": "",
            })
    return refs


def verify_referenced_file_hashes(expected_hashes: dict[str, str]) -> None:
    """Re-hash referenced script files immediately before launch and abort on mismatch."""
    for path_str, expected_sha in expected_hashes.items():
        if expected_sha == "MISSING":
            raise ValueError(f"Referenced script file missing at approval time: {path_str}")
        target = Path(path_str)
        if not target.is_file():
            raise ValueError(f"Referenced script file disappeared before execution: {path_str}")
        actual_sha = hashlib.sha256(target.read_bytes()).hexdigest()
        if actual_sha != expected_sha:
            raise ValueError(
                f"Referenced script hash mismatch for {path_str}: "
                f"expected {expected_sha[:12]}, got {actual_sha[:12]}"
            )


def _classify_via_powershell_ast(script: str, ps_exe: str) -> RiskLevel:
    """Parse script via PowerShell AST; return 'low' only for strictly allowlisted cmdlets."""
    allowed_list = ",".join(f"'{c}'" for c in sorted(LOW_RISK_CMDLETS))
    encoded_target = base64.b64encode(script.encode("utf-8")).decode("ascii")
    ast_probe = (
        "$ErrorActionPreference='Stop'\n"
        f"$allowed = @({allowed_list})\n"
        f"$src = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('{encoded_target}'))\n"
        "$tokens = $null; $errors = $null\n"
        "$ast = [System.Management.Automation.Language.Parser]::ParseInput($src, [ref]$tokens, [ref]$errors)\n"
        "if ($errors -and $errors.Count -gt 0) { Write-Output 'high'; exit 0 }\n"
        "$forbiddenTypes = @("
        "[System.Management.Automation.Language.ScriptBlockExpressionAst],"
        "[System.Management.Automation.Language.SubExpressionAst],"
        "[System.Management.Automation.Language.AssignmentStatementAst],"
        "[System.Management.Automation.Language.RedirectionAst],"
        "[System.Management.Automation.Language.InvokeMemberExpressionAst],"
        "[System.Management.Automation.Language.TypeExpressionAst]"
        ")\n"
        "foreach ($t in $forbiddenTypes) {\n"
        "  $hits = $ast.FindAll({ param($n) $n -is $t }, $true)\n"
        "  if ($hits.Count -gt 0) { Write-Output 'high'; exit 0 }\n"
        "}\n"
        "$cmds = $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.CommandAst] }, $true)\n"
        "if ($cmds.Count -eq 0) { Write-Output 'high'; exit 0 }\n"
        "foreach ($c in $cmds) {\n"
        "  if ($c.InvocationOperator -ne [System.Management.Automation.Language.TokenKind]::Unknown) { Write-Output 'high'; exit 0 }\n"
        "  $name = $c.GetCommandName()\n"
        "  if (-not $name -or ($allowed -notcontains $name.ToLowerInvariant())) { Write-Output 'high'; exit 0 }\n"
        "}\n"
        "Write-Output 'low'\n"
    )
    try:
        proc = subprocess.run(
            [ps_exe, "-NoProfile", "-NonInteractive", "-EncodedCommand", encode_powershell_command(ast_probe)],
            capture_output=True,
            text=True,
            timeout=10,
            encoding="utf-8",
            errors="replace",
        )
        if proc.returncode == 0 and proc.stdout.strip().lower() == "low":
            return "low"
    except Exception:
        pass
    return "high"


def classify_powershell_risk(script: str) -> RiskLevel:
    """Classify risk using PowerShell's AST parser; defaults strictly to 'high'."""
    if _BLENDER_PY_RE.search(script):
        return "high"
    if contains_suspicious_unicode(script):
        return "high"
    ps_exe = get_powershell_executable()
    if not ps_exe:
        return "high"
    return _classify_via_powershell_ast(script, ps_exe)


def _create_kill_on_close_job() -> int | None:
    """Create a Windows Job Object with JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE."""
    if os.name != "nt":
        return None
    try:
        kernel32 = ctypes.windll.kernel32
        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            return None

        class JobObjectBasicLimitInfo(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", ctypes.c_uint32),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", ctypes.c_uint32),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", ctypes.c_uint32),
                ("SchedulingClass", ctypes.c_uint32),
            ]

        class IoCounters(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", ctypes.c_uint64),
                ("WriteOperationCount", ctypes.c_uint64),
                ("OtherOperationCount", ctypes.c_uint64),
                ("ReadTransferCount", ctypes.c_uint64),
                ("WriteTransferCount", ctypes.c_uint64),
                ("OtherTransferCount", ctypes.c_uint64),
            ]

        class JobObjectExtendedLimitInfo(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", JobObjectBasicLimitInfo),
                ("IoInfo", IoCounters),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        info = JobObjectExtendedLimitInfo()
        info.BasicLimitInformation.LimitFlags = 0x00002000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        ok = kernel32.SetInformationJobObject(
            job, 9, ctypes.byref(info), ctypes.sizeof(info)
        )
        if not ok:
            kernel32.CloseHandle(job)
            return None
        return int(job)
    except Exception:
        return None


def _assign_process_to_job(job: int, proc: subprocess.Popen) -> None:
    if os.name == "nt" and job:
        try:
            ctypes.windll.kernel32.AssignProcessToJobObject(job, int(proc._handle))
        except Exception:
            pass


def _close_job(job: int | None) -> None:
    if os.name == "nt" and job:
        try:
            ctypes.windll.kernel32.TerminateJobObject(job, 1)
        except Exception:
            pass
        try:
            ctypes.windll.kernel32.CloseHandle(job)
        except Exception:
            pass


def execute_powershell(
    script: str,
    *,
    cwd: str | None = None,
    timeout: int = DEFAULT_TIMEOUT_SECONDS,
    mode: PowerShellMode = "background",
    expected_file_hashes: dict[str, str] | None = None,
    max_timeout: int = MAX_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Execute an approved PowerShell script with Job Object cleanup and hash verification."""
    effective_timeout, effective_mode = validate_powershell_request(
        script, timeout=timeout, mode=mode, max_timeout=max_timeout
    )
    if expected_file_hashes:
        verify_referenced_file_hashes(expected_file_hashes)

    ps_exe = get_powershell_executable()
    if not ps_exe:
        return {
            "success": False,
            "stdout": "",
            "stderr": "No PowerShell executable (pwsh or powershell) found in PATH.",
            "exit_code": -1,
            "timed_out": False,
            "duration_ms": 0.0,
        }

    wrapped = wrap_powershell_script(script)
    encoded = encode_powershell_command(wrapped)
    cmd = [ps_exe, "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded]

    start = time.monotonic()
    if effective_mode == "gui":
        creationflags = 0x00000008 if os.name == "nt" else 0  # DETACHED_PROCESS
        proc = subprocess.Popen(
            cmd,
            cwd=cwd or None,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
            start_new_session=(os.name != "nt"),
        )
        return {
            "success": True,
            "launched": True,
            "pid": proc.pid,
            "stdout": "",
            "stderr": "",
            "exit_code": None,
            "timed_out": False,
            "duration_ms": round((time.monotonic() - start) * 1000, 1),
        }

    job = _create_kill_on_close_job()
    popen_kwargs: dict[str, Any] = {
        "cwd": cwd or None,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
    }
    if os.name != "nt":
        popen_kwargs["start_new_session"] = True

    proc = subprocess.Popen(cmd, **popen_kwargs)
    if job is not None:
        _assign_process_to_job(job, proc)

    timed_out = False
    try:
        stdout, stderr = proc.communicate(timeout=effective_timeout)
        exit_code = proc.returncode
    except subprocess.TimeoutExpired:
        timed_out = True
        if job is not None:
            _close_job(job)
            job = None
        elif os.name != "nt":
            import signal

            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except Exception:
                proc.kill()
        else:
            proc.kill()
        try:
            stdout, stderr = proc.communicate(timeout=2)
        except Exception:
            stdout, stderr = "", ""
        exit_code = -1
    finally:
        if job is not None and timed_out:
            _close_job(job)
        elif os.name == "nt" and job is not None:
            ctypes.windll.kernel32.CloseHandle(job)

    return {
        "success": (not timed_out) and exit_code == 0,
        "stdout": stdout or "",
        "stderr": stderr or ("Execution timed out and process tree was terminated." if timed_out else ""),
        "exit_code": exit_code,
        "timed_out": timed_out,
        "duration_ms": round((time.monotonic() - start) * 1000, 1),
        "platform": sys.platform,
    }
