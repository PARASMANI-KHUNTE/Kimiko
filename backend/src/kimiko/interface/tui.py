"""Kimiko TUI — full-screen terminal chat panel inspired by Codex & OpenCode."""

from __future__ import annotations

import asyncio
from typing import Any

from rich.markup import escape
from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Footer, Input, Markdown, Static

from kimiko.interface import tui_client

_MODES = ("chat", "agent", "swarm")

_HELP_TEXT = """\
**Slash Commands**
- `/mode chat|agent|swarm` — switch execution mode (or `Ctrl+M`)
- `/model <name>` — switch active model
- `/verify on|off` — toggle Swarm verifier pass
- `/session <id>` — change memory session ID
- `/models` — list models from API
- `/memory` — show stored facts
- `/plugins` — list loaded plugins
- `/providers` — list configured AI providers
- `/provider <id> [model]` — switch active AI provider
- `/route [task] [provider_id] [model]` — show or set task-based routing rules
- `/approve [id]` — approve pending OS action
- `/deny [id]` — deny pending OS action
- `/clear` — clear transcript (or `Ctrl+L`)
- `/exit` / `/quit` — leave Kimiko TUI

**Shortcuts**: `Ctrl+B` sidebar · `Ctrl+M` cycle mode · `Esc` stop stream · `Ctrl+L` clear
"""


class KimikoTUI(App[None]):
    """Full-screen interactive TUI chat, agent, and swarm panel."""

    TITLE = "Kimiko"
    CSS = """
    Screen {
        background: #0b0d12;
        color: #f0f1f4;
    }

    #topbar {
        height: 3;
        background: #13161d;
        border-bottom: solid #2a2e38;
        padding: 0 2;
        content-align: left middle;
    }

    #main-body {
        height: 1fr;
    }

    #transcript {
        width: 1fr;
        padding: 1 2;
        background: #0b0d12;
    }

    #sidebar {
        width: 36;
        background: #111318;
        border-left: solid #2a2e38;
        padding: 1 2;
    }

    #sidebar.hidden {
        display: none;
    }

    .side-title {
        color: #ff8c00;
        text-style: bold;
        margin-bottom: 1;
    }

    .side-box {
        background: #161920;
        border: round #2a2e38;
        padding: 1;
        margin-bottom: 1;
    }

    .msg-user {
        background: #1c2230;
        border-left: thick #ff8c00;
        padding: 0 1;
        margin: 0 0 1 4;
    }

    .msg-assistant {
        background: #14171f;
        border-left: thick #38bdf8;
        padding: 0 1;
        margin: 0 4 1 0;
    }

    .msg-system {
        color: #9ca3af;
        padding: 0 1;
        margin: 0 0 1 0;
    }

    .msg-error {
        color: #f87171;
        border-left: thick #ef4444;
        background: #241315;
        padding: 0 1;
        margin: 0 0 1 0;
    }

    #composer-wrap {
        height: auto;
        background: #111318;
        border-top: solid #2a2e38;
        padding: 1 2;
    }

    #composer-hint {
        color: #7d838f;
        height: 1;
        margin-bottom: 0;
    }

    #composer {
        background: #161920;
        border: round #2a2e38;
    }

    #composer:focus {
        border: round #ff8c00;
    }
    """

    BINDINGS = [
        Binding("ctrl+l", "clear_transcript", "Clear", show=True),
        Binding("ctrl+b", "toggle_sidebar", "Sidebar", show=True),
        Binding("ctrl+m", "cycle_mode", "Mode", show=True),
        Binding("escape", "stop_stream", "Stop", show=True),
        Binding("ctrl+c", "quit", "Quit", show=True),
    ]

    def __init__(
        self,
        *,
        api_url: str,
        headers: dict[str, str],
        model: str,
        mode: str = "chat",
        session_id: str = "tui-session",
    ) -> None:
        super().__init__()
        self.api_url = api_url
        self.headers = headers
        self.model = model
        self.mode = mode if mode in _MODES else "chat"
        self.session_id = session_id
        self.verify_swarm = False
        self.health_text = "checking…"
        self.pending_approval: dict[str, Any] | None = None
        self.swarm_tasks: list[dict[str, Any]] = []
        self.activity_lines: list[str] = []
        self._cancel_event: asyncio.Event | None = None
        self._streaming = False

    def compose(self) -> ComposeResult:
        yield Static("", id="topbar")
        with Horizontal(id="main-body"):
            with VerticalScroll(id="transcript"):
                yield Markdown(
                    "### 🏯 Kimiko Terminal\n"
                    "Interactive **Chat**, **Agent**, and **Swarm (DAG)** panel.\n"
                    "Type `/help` for slash commands.",
                    classes="msg-system",
                )
            with Vertical(id="sidebar"):
                yield Static("CONTEXT", classes="side-title")
                yield Static("", id="side-context", classes="side-box")
                yield Static("ACTIVITY / SWARM", classes="side-title")
                yield Static("Idle.", id="side-activity", classes="side-box")
                yield Static("OS APPROVAL", classes="side-title")
                yield Static("No pending approval.", id="side-approval", classes="side-box")
        with Vertical(id="composer-wrap"):
            yield Static("", id="composer-hint")
            yield Input(placeholder="Ask Kimiko anything… or type /help", id="composer")
        yield Footer()

    def on_mount(self) -> None:
        self._refresh_chrome()
        self.query_one("#composer", Input).focus()
        self._probe_health()
        self.set_interval(5.0, self._poll_status)

    def _refresh_chrome(self) -> None:
        mode_color = {"chat": "cyan", "agent": "yellow", "swarm": "magenta"}[self.mode]
        status_dot = "green" if self.health_text == "ok" else "red" if self.health_text == "offline" else "yellow"
        verify_tag = " · verify" if (self.mode == "swarm" and self.verify_swarm) else ""
        topbar = (
            f"[bold #ff8c00]🏯 Kimiko[/bold #ff8c00]   "
            f"[{mode_color} bold]{self.mode.upper()}{verify_tag}[/{mode_color} bold]   "
            f"[dim]model:[/dim] {escape(self.model)}   "
            f"[dim]session:[/dim] {escape(self.session_id)}   "
            f"[{status_dot}]● {escape(self.health_text)}[/{status_dot}]"
        )
        self.query_one("#topbar", Static).update(topbar)

        ctx = (
            f"[bold]Mode:[/bold] {self.mode}\n"
            f"[bold]Model:[/bold] {escape(self.model)}\n"
            f"[bold]Verify:[/bold] {'on' if self.verify_swarm else 'off'}\n"
            f"[bold]Session:[/bold] {escape(self.session_id)}\n"
            f"[bold]API:[/bold] {escape(self.health_text)}"
        )
        self.query_one("#side-context", Static).update(ctx)

        state_hint = "Streaming… press Esc to stop" if self._streaming else "Enter to send · /help for commands"
        self.query_one("#composer-hint", Static).update(
            f"[{mode_color}]{self.mode.upper()}[/{mode_color}] · {state_hint}"
        )

    def _refresh_activity(self) -> None:
        lines: list[str] = []
        if self.swarm_tasks:
            for t in self.swarm_tasks:
                st = t.get("status", "pending")
                color = {
                    "completed": "green",
                    "running": "yellow",
                    "pending": "dim",
                }.get(st, "red")
                lines.append(
                    f"[bold]{escape(str(t.get('id', '?')))}[/bold] "
                    f"({escape(str(t.get('role', '')))}) [{color}]{st}[/{color}]\n"
                    f"  {escape(str(t.get('title', '')))[:28]}"
                )
        elif self.activity_lines:
            lines.extend(self.activity_lines[-8:])
        else:
            lines.append("[dim]Idle.[/dim]")
        self.query_one("#side-activity", Static).update("\n".join(lines))

    def _refresh_approval(self) -> None:
        box = self.query_one("#side-approval", Static)
        if not self.pending_approval:
            box.update("[dim]No pending approval.[/dim]")
            return
        aid = escape(str(self.pending_approval.get("id", "?")))
        atype = escape(str(self.pending_approval.get("type", "action")))
        summary = (
            self.pending_approval.get("command")
            or self.pending_approval.get("path")
            or self.pending_approval.get("action")
            or atype
        )
        box.update(
            f"[bold yellow]Action {aid}[/bold yellow] ({atype})\n"
            f"{escape(str(summary))[:100]}\n\n"
            "[dim]Type /approve or /deny[/dim]"
        )

    def _append_widget(self, widget: Any) -> Any:
        transcript = self.query_one("#transcript", VerticalScroll)
        transcript.mount(widget)
        transcript.scroll_end(animate=False)
        return widget

    def _log_system(self, text: str) -> None:
        self._append_widget(Markdown(text, classes="msg-system"))

    def _log_error(self, text: str) -> None:
        self._append_widget(Static(f"⚠ {escape(text)}", classes="msg-error"))

    def _poll_status(self) -> None:
        if not self.is_running:
            return
        self._probe_health()

    @work(exclusive=False)
    async def _probe_health(self) -> None:
        ok, status = await tui_client.check_health(self.api_url)
        self.health_text = status if ok else "offline"
        try:
            data = await tui_client.get_json(self.api_url, self.headers, "/agent/approvals/pending")
            self.pending_approval = data.get("pending")
        except Exception:
            self.pending_approval = None
        self._refresh_chrome()
        self._refresh_approval()

    def action_clear_transcript(self) -> None:
        transcript = self.query_one("#transcript", VerticalScroll)
        transcript.remove_children()
        self.swarm_tasks = []
        self.activity_lines = []
        self._refresh_activity()
        self._log_system("Transcript cleared.")

    def action_toggle_sidebar(self) -> None:
        sidebar = self.query_one("#sidebar", Vertical)
        sidebar.toggle_class("hidden")

    def action_cycle_mode(self) -> None:
        idx = (_MODES.index(self.mode) + 1) % len(_MODES)
        self.mode = _MODES[idx]
        self._refresh_chrome()
        self._log_system(f"Switched mode to **{self.mode.upper()}**.")

    def action_stop_stream(self) -> None:
        if self._cancel_event is not None:
            self._cancel_event.set()
            self._log_system("_Stopped generation._")

    async def on_input_submitted(self, event: Input.Submitted) -> None:
        raw = event.value.strip()
        event.input.value = ""
        if not raw:
            return

        cmd = tui_client.parse_slash_command(raw)
        if cmd is not None:
            await self._handle_slash_command(cmd)
            return

        if self._streaming:
            self._log_error("A response is already streaming. Press Esc to stop it first.")
            return

        self._append_widget(Static(f"[bold #ff8c00]You[/bold #ff8c00]\n{escape(raw)}", classes="msg-user"))
        self._run_prompt(raw)

    async def _handle_slash_command(self, cmd: tui_client.SlashCommand) -> None:
        name, arg = cmd.name, cmd.arg
        if name in ("exit", "quit", "q"):
            self.exit()
        elif name == "help":
            self._log_system(_HELP_TEXT)
        elif name == "clear":
            self.action_clear_transcript()
        elif name == "mode":
            target = arg.lower()
            if target in _MODES:
                self.mode = target
                self._refresh_chrome()
                self._log_system(f"Switched mode to **{self.mode.upper()}**.")
            else:
                self._log_error("Usage: /mode chat | agent | swarm")
        elif name == "model":
            if arg:
                self.model = arg
                self._refresh_chrome()
                self._log_system(f"Model set to `{self.model}`.")
            else:
                self._log_error("Usage: /model <model-name>")
        elif name == "verify":
            val = arg.lower()
            if val in ("on", "true", "1"):
                self.verify_swarm = True
            elif val in ("off", "false", "0"):
                self.verify_swarm = False
            else:
                self.verify_swarm = not self.verify_swarm
            self._refresh_chrome()
            self._log_system(f"Swarm verification: **{'ON' if self.verify_swarm else 'OFF'}**.")
        elif name == "session":
            if arg:
                self.session_id = arg
                self._refresh_chrome()
                self._log_system(f"Session set to `{self.session_id}`.")
            else:
                self._log_error("Usage: /session <session-id>")
        elif name in ("models", "memory", "plugins", "providers"):
            self._fetch_info(name)
        elif name == "provider":
            parts = arg.split()
            if not parts:
                self._log_error("Usage: /provider <provider_id> [model]")
            else:
                self._switch_provider(parts[0], parts[1] if len(parts) > 1 else None)
        elif name == "route":
            parts = arg.split()
            if not parts:
                self._show_routing()
            elif len(parts) == 3:
                self._set_route(parts[0], parts[1], parts[2])
            else:
                self._log_error("Usage: /route [task_type provider_id model]")
        elif name in ("approve", "deny"):
            target_id = arg or (
                str(self.pending_approval.get("id", "")) if self.pending_approval else ""
            )
            if not target_id:
                self._log_error("No pending approval action found.")
                return
            self._submit_approval(target_id, name == "approve")
        else:
            self._log_error(f"Unknown command `/{name}`. Type /help.")

    @work(exclusive=False)
    async def _fetch_info(self, kind: str) -> None:
        endpoints = {
            "models": "/models/catalog",
            "memory": "/memory/facts?user_id=default",
            "plugins": "/plugins",
            "providers": "/providers",
        }
        try:
            data = await tui_client.get_json(self.api_url, self.headers, endpoints[kind])
            if kind == "models":
                rows = data.get("models", [])
                md = "**Models**\n" + "\n".join(
                    f"- `{m.get('id')}` ({'available' if m.get('available') else 'not pulled'})"
                    for m in rows[:20]
                )
            elif kind == "memory":
                rows = data.get("facts", [])
                md = "**Stored Facts**\n" + (
                    "\n".join(f"- [{f.get('category', 'general')}] {f.get('fact', '')}" for f in rows[:20])
                    if rows
                    else "_No facts stored yet._"
                )
            elif kind == "plugins":
                rows = data.get("plugins", [])
                md = "**Plugins**\n" + (
                    "\n".join(
                        f"- `{p.get('name')}` v{p.get('version', '?')} ({'on' if p.get('enabled', True) else 'off'})"
                        for p in rows
                    )
                    if rows
                    else "_No plugins installed._"
                )
            else:
                rows = data.get("providers", [])
                md = "**Providers**\n" + "\n".join(
                    f"- `{p.get('id')}` ({p.get('type')})"
                    for p in rows
                )
            self._log_system(md)
        except Exception as exc:
            self._log_error(f"Failed to load {kind}: {exc}")

    @work(exclusive=False)
    async def _submit_approval(self, action_id: str, approve: bool) -> None:
        try:
            await tui_client.decide_approval(
                self.api_url, self.headers, action_id=action_id, approve=approve
            )
            self.pending_approval = None
            self._refresh_approval()
            self._log_system(f"Approval `{action_id}` **{'approved' if approve else 'denied'}**.")
        except Exception as exc:
            self._log_error(f"Approval failed: {exc}")

    @work(exclusive=False)
    async def _switch_provider(self, provider_id: str, model: str | None) -> None:
        payload: dict[str, Any] = {"provider_id": provider_id}
        if model:
            payload["model"] = model
        try:
            active = await tui_client.send_json(
                self.api_url, self.headers, "POST", "/providers/active", payload
            )
            new_model = str(active.get("model") or self.model)
            self.model = new_model
            self._refresh_chrome()
            self._log_system(
                f"Active provider switched to **{active.get('provider_id', provider_id)}** (`{new_model}`)."
            )
        except Exception as exc:
            self._log_error(f"Failed to switch provider: {exc}")

    @work(exclusive=False)
    async def _show_routing(self) -> None:
        try:
            data = await tui_client.get_json(self.api_url, self.headers, "/providers/routing")
            rows = data.get("routes", [])
            md = "**Task-Based Routing & Counters**\n" + "\n".join(
                f"- `{r.get('task_type')}` → `{r.get('provider_id')}` / `{r.get('model')}` "
                f"(calls: {r.get('calls', 0)}, {'custom' if r.get('is_custom') else 'default'})"
                for r in rows
            )
            self._log_system(md)
        except Exception as exc:
            self._log_error(f"Failed to load routing: {exc}")

    @work(exclusive=False)
    async def _set_route(self, task_type: str, provider_id: str, model: str) -> None:
        try:
            await tui_client.send_json(
                self.api_url,
                self.headers,
                "PUT",
                f"/providers/routing/{task_type}",
                {"provider_id": provider_id, "model": model},
            )
            self._log_system(
                f"Routed **`{task_type}`** → `{provider_id}` / `{model}`."
            )
        except Exception as exc:
            self._log_error(f"Failed to set route: {exc}")

    @work(exclusive=True)
    async def _run_prompt(self, prompt: str) -> None:
        cancel = asyncio.Event()
        self._cancel_event = cancel
        self._streaming = True
        self.swarm_tasks = []
        self.activity_lines = []
        self._refresh_chrome()
        self._refresh_activity()

        assistant_md = Markdown("…", classes="msg-assistant")
        self._append_widget(assistant_md)
        transcript = self.query_one("#transcript", VerticalScroll)

        try:
            if self.mode == "chat":
                acc: list[str] = []
                async for kind, text in tui_client.stream_chat(
                    self.api_url,
                    self.headers,
                    message=prompt,
                    model=self.model,
                    session_id=self.session_id,
                ):
                    if cancel.is_set():
                        break
                    if kind == "token":
                        acc.append(text)
                        await assistant_md.update("".join(acc))
                        transcript.scroll_end(animate=False)
                    elif kind == "error":
                        self._log_error(text)
                        break
                if not acc and not cancel.is_set():
                    await assistant_md.update("_(No response received.)_")

            elif self.mode == "agent":
                final_answer = ""
                async for ev in tui_client.stream_agent(
                    self.api_url,
                    self.headers,
                    goal=prompt,
                    session_id=self.session_id,
                ):
                    if cancel.is_set():
                        break
                    ev_type = ev.get("event")
                    if ev_type == "thought":
                        self.activity_lines.append(f"[cyan]thought[/cyan]: {escape(str(ev.get('data', ''))[:45])}")
                    elif ev_type == "tool_call":
                        self.activity_lines.append(f"[yellow]tool[/yellow]: {escape(str(ev.get('tool', '')))}")
                    elif ev_type == "observation":
                        self.activity_lines.append(f"[green]obs[/green]: {escape(str(ev.get('data', ''))[:40])}")
                    elif ev_type == "answer":
                        final_answer = str(ev.get("data", ""))
                        await assistant_md.update(final_answer)
                        transcript.scroll_end(animate=False)
                    elif ev_type == "error":
                        self._log_error(str(ev.get("data", "Agent error")))
                        break
                    self._refresh_activity()
                if not final_answer and not cancel.is_set():
                    await assistant_md.update("_(Agent finished without final answer.)_")

            else:  # swarm
                final_answer = ""
                async for ev in tui_client.stream_swarm(
                    self.api_url,
                    self.headers,
                    goal=prompt,
                    session_id=self.session_id,
                    verify=self.verify_swarm,
                ):
                    if cancel.is_set():
                        break
                    ev_type = ev.get("event")
                    if ev_type == "plan":
                        self.swarm_tasks = [
                            {**st, "status": "pending"} for st in ev.get("subtasks", [])
                        ]
                    elif ev_type == "subtask_start":
                        tid = ev.get("task_id")
                        for t in self.swarm_tasks:
                            if t.get("id") == tid:
                                t["status"] = "running"
                    elif ev_type == "subtask_done":
                        tid = ev.get("task_id")
                        for t in self.swarm_tasks:
                            if t.get("id") == tid:
                                t["status"] = ev.get("status", "completed")
                    elif ev_type == "synthesis":
                        await assistant_md.update("_Synthesizing specialist findings…_")
                    elif ev_type == "answer":
                        final_answer = str(ev.get("data", ""))
                        await assistant_md.update(final_answer)
                        transcript.scroll_end(animate=False)
                    elif ev_type == "error":
                        self._log_error(str(ev.get("data", "Swarm error")))
                        break
                    self._refresh_activity()
                if not final_answer and not cancel.is_set():
                    await assistant_md.update("_(Swarm finished without final answer.)_")

        except Exception as exc:
            self._log_error(str(exc))
        finally:
            self._streaming = False
            self._cancel_event = None
            self._refresh_chrome()
            self._refresh_activity()
            transcript.scroll_end(animate=False)
