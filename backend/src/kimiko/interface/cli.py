"""Kimiko CLI — a beautiful terminal interface for the AI agent.

Commands:
    kimiko chat             Interactive chat session
    kimiko ask "question"   One-shot question
    kimiko memory           View stored facts and memories
    kimiko plugins          List loaded plugins
    kimiko status           Check system health
"""

from __future__ import annotations

import json

import httpx
import typer
from rich import box
from rich.console import Console
from rich.panel import Panel
from rich.prompt import Prompt
from rich.table import Table

from kimiko.config import get_settings

console = Console()
settings = get_settings()
app = typer.Typer(
    name="kimiko",
    help="🏯 Kimiko AI — Your local intelligent assistant.",
    add_completion=False,
)

_connect_host = "127.0.0.1" if settings.api_host == "0.0.0.0" else settings.api_host
API_URL = f"http://{_connect_host}:{settings.api_port}/v1"


def _get_headers() -> dict:
    return {"X-API-Key": settings.api_secret_key, "Content-Type": "application/json"}


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  STATUS
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
@app.command()
def status():
    """Check if the Kimiko API is online."""
    try:
        with httpx.Client(timeout=5.0) as client:
            resp = client.get(f"{API_URL.replace('/v1','')}/health")
            if resp.status_code == 200:
                console.print(Panel(
                    "[bold green]✅ Kimiko is online[/bold green]",
                    title="System Status",
                    border_style="green",
                ))
            else:
                console.print(Panel(
                    f"[bold yellow]⚠️ Unexpected status: {resp.status_code}[/bold yellow]",
                    title="System Status",
                    border_style="yellow",
                ))
    except httpx.ConnectError:
        console.print(Panel(
            "[bold red]❌ Kimiko is offline[/bold red]\n\nRun: docker-compose up -d",
            title="System Status",
            border_style="red",
        ))
    except httpx.HTTPError as exc:
        console.print(Panel(
            f"[bold red]❌ HTTP error: {exc}[/bold red]",
            title="System Status",
            border_style="red",
        ))


def _stream_chat_reply(client: httpx.Client, payload: dict) -> str | None:
    """Stream SSE tokens from ``/chat/stream`` and print them live."""
    full_chunks: list[str] = []
    saw_done = False

    with client.stream("POST", f"{API_URL}/chat/stream", json=payload) as resp:
        if resp.status_code != 200:
            body = resp.read().decode("utf-8", errors="replace")
            console.print(f"[red]Error {resp.status_code}: {body}[/red]")
            return None

        console.print("[bold cyan]🏯 Kimiko[/bold cyan]")
        for raw_line in resp.iter_lines():
            if not raw_line or not raw_line.startswith("data:"):
                continue
            data_str = raw_line[5:].lstrip()
            if data_str == "[DONE]":
                saw_done = True
                break
            try:
                event = json.loads(data_str)
            except json.JSONDecodeError:
                continue

            ev_type = event.get("event")
            if ev_type == "token":
                token = event.get("data", "")
                if isinstance(token, str) and token:
                    full_chunks.append(token)
                    console.print(token, end="", markup=False, soft_wrap=True)
            elif ev_type == "error":
                err_msg = event.get("data", "Stream error")
                console.print(f"\n[red]❌ {err_msg}[/red]")
                return None
            elif ev_type == "done":
                saw_done = True
                break
            else:
                delta = (
                    event.get("choices", [{}])[0]
                    .get("delta", {})
                    .get("content", "")
                )
                if isinstance(delta, str) and delta:
                    full_chunks.append(delta)
                    console.print(delta, end="", markup=False, soft_wrap=True)

        console.print()
        if not saw_done:
            console.print("[yellow]⚠️ Stream ended unexpectedly before completion.[/yellow]")
        return "".join(full_chunks)


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  ASK (one-shot)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
@app.command()
def ask(
    question: str = typer.Argument(..., help="Your question for Kimiko."),
    model: str = typer.Option(settings.default_model, help="Model to use."),
):
    """Ask Kimiko a one-shot question."""
    console.print()
    console.print(f"[dim]→ Asking: {question}[/dim]")
    console.print()

    payload = {"message": question, "model": model}

    try:
        with httpx.Client(timeout=120.0, headers=_get_headers()) as client:
            _stream_chat_reply(client, payload)
    except httpx.ConnectError:
        console.print("[red]❌ Cannot connect to Kimiko. Is the API running?[/red]")
    except httpx.HTTPError as exc:
        console.print(f"[red]❌ Request failed: {exc}[/red]")


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  CHAT (interactive session)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
@app.command()
def chat(
    model: str = typer.Option(settings.default_model, help="Model to use."),
    session: str = typer.Option("cli-session", help="Session ID for memory."),
):
    """Start an interactive chat session with Kimiko."""
    console.print(Panel(
        "[bold cyan]🏯 Kimiko Chat[/bold cyan]\n"
        "[dim]Type your message and press Enter. Type 'exit' or 'quit' to leave.[/dim]",
        border_style="cyan",
        box=box.DOUBLE,
    ))

    with httpx.Client(timeout=120.0, headers=_get_headers()) as client:
        while True:
            try:
                user_input = Prompt.ask("\n[bold green]You[/bold green]")
            except (KeyboardInterrupt, EOFError):
                break

            if user_input.strip().lower() in ("exit", "quit", "bye"):
                console.print("\n[dim]👋 Goodbye![/dim]")
                break

            if not user_input.strip():
                continue

            payload = {
                "message": user_input,
                "model": model,
                "session_id": session,
            }

            try:
                console.print()
                _stream_chat_reply(client, payload)
            except httpx.ConnectError:
                console.print("[red]❌ Connection lost.[/red]")
                break
            except httpx.HTTPError as exc:
                console.print(f"[red]❌ Request failed: {exc}[/red]")


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  MEMORY
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
@app.command()
def memory(
    user_id: str = typer.Option("default", help="User ID to query facts for."),
):
    """View Kimiko's stored memories and facts."""
    console.print(Panel(
        "[bold]🧠 Kimiko Memory Explorer[/bold]",
        border_style="magenta",
    ))

    try:
        with httpx.Client(timeout=10.0, headers=_get_headers()) as client:
            resp = client.get(f"{API_URL}/memory/facts", params={"user_id": user_id})

            if resp.status_code == 200:
                facts = resp.json().get("facts", [])
                if not facts:
                    console.print("[dim]No facts stored yet. Start chatting![/dim]")
                    return

                table = Table(
                    title="Stored Facts",
                    box=box.ROUNDED,
                    border_style="magenta",
                )
                table.add_column("Category", style="cyan", width=15)
                table.add_column("Fact", style="white")
                table.add_column("Confidence", style="green", justify="center", width=12)

                for f in facts:
                    conf = f.get("confidence", 0)
                    conf_str = f"{conf:.0%}" if isinstance(conf, float) else str(conf)
                    table.add_row(
                        f.get("category", "—"),
                        f.get("fact", "—"),
                        conf_str,
                    )

                console.print(table)
            elif resp.status_code == 404:
                console.print("[dim]Memory API endpoint not found. Is the API up to date?[/dim]")
            else:
                console.print(f"[red]Error {resp.status_code}: {resp.text}[/red]")

    except httpx.ConnectError:
        console.print("[red]❌ Cannot connect to Kimiko.[/red]")
    except httpx.HTTPError as exc:
        console.print(f"[red]❌ Request failed: {exc}[/red]")


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  PLUGINS
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
@app.command()
def plugins():
    """List all loaded Kimiko plugins."""
    console.print(Panel(
        "[bold]🔌 Installed Plugins[/bold]",
        border_style="blue",
    ))

    try:
        with httpx.Client(timeout=10.0, headers=_get_headers()) as client:
            resp = client.get(f"{API_URL}/plugins")

            if resp.status_code == 200:
                plugin_list = resp.json().get("plugins", [])
                if not plugin_list:
                    console.print("[dim]No plugins installed.[/dim]")
                    return

                table = Table(box=box.ROUNDED, border_style="blue")
                table.add_column("Name", style="cyan bold")
                table.add_column("Version", style="green")
                table.add_column("Author", style="white")
                table.add_column("Capabilities", style="yellow")

                for p in plugin_list:
                    caps = ", ".join(p.get("capabilities", []))
                    table.add_row(
                        p.get("name", "—"),
                        p.get("version", "—"),
                        p.get("author", "—"),
                        caps or "—",
                    )

                console.print(table)
            elif resp.status_code == 404:
                console.print("[dim]Plugins API not found.[/dim]")
            else:
                console.print(f"[red]Error {resp.status_code}[/red]")

    except httpx.ConnectError:
        console.print("[red]❌ Cannot connect to Kimiko.[/red]")
    except httpx.HTTPError as exc:
        console.print(f"[red]❌ Request failed: {exc}[/red]")


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  PROVIDERS & TASK ROUTING
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
@app.command()
def providers():
    """List configured AI providers and the active default."""
    try:
        with httpx.Client(timeout=10.0, headers=_get_headers()) as client:
            resp = client.get(f"{API_URL}/providers")
            if resp.status_code != 200:
                console.print(f"[red]Error {resp.status_code}: {resp.text}[/red]")
                return
            data = resp.json()
            active_id = data.get("active", {}).get("provider_id")
            table = Table(title="AI Providers", box=box.ROUNDED, border_style="cyan")
            table.add_column("ID", style="cyan bold")
            table.add_column("Type", style="yellow")
            table.add_column("Default Model", style="white")
            table.add_column("Status", style="green")
            for p in data.get("providers", []):
                status_str = "ACTIVE" if p.get("id") == active_id else ("enabled" if p.get("enabled") else "disabled")
                table.add_row(
                    str(p.get("id", "")),
                    str(p.get("type", "")),
                    str(p.get("default_model", "")),
                    status_str,
                )
            console.print(table)
    except httpx.HTTPError as exc:
        console.print(f"[red]❌ Request failed: {exc}[/red]")


@app.command("use-provider")
def use_provider(
    provider_id: str = typer.Argument(..., help="Configured provider ID to activate."),
    model: str | None = typer.Option(None, help="Optional model override."),
):
    """Switch the active default AI provider (and optional model)."""
    payload: dict[str, str] = {"provider_id": provider_id}
    if model:
        payload["model"] = model
    try:
        with httpx.Client(timeout=10.0, headers=_get_headers()) as client:
            resp = client.post(f"{API_URL}/providers/active", json=payload)
            if resp.status_code != 200:
                console.print(f"[red]Error {resp.status_code}: {resp.text}[/red]")
                return
            active = resp.json()
            console.print(
                f"[green]✅ Active provider:[/green] [bold]{active.get('provider_id')}[/bold] "
                f"([cyan]{active.get('model')}[/cyan])"
            )
    except httpx.HTTPError as exc:
        console.print(f"[red]❌ Request failed: {exc}[/red]")


@app.command()
def routing():
    """Show task-based provider/model switching rules and call counters."""
    try:
        with httpx.Client(timeout=10.0, headers=_get_headers()) as client:
            resp = client.get(f"{API_URL}/providers/routing")
            if resp.status_code != 200:
                console.print(f"[red]Error {resp.status_code}: {resp.text}[/red]")
                return
            table = Table(title="Task-Based Routing & Counters", box=box.ROUNDED, border_style="magenta")
            table.add_column("Task", style="cyan bold")
            table.add_column("Provider", style="yellow")
            table.add_column("Model", style="white")
            table.add_column("Calls", justify="right", style="green")
            table.add_column("Mode", style="dim")
            for r in resp.json().get("routes", []):
                table.add_row(
                    str(r.get("task_type", "")),
                    str(r.get("provider_id", "")),
                    str(r.get("model", "")),
                    str(r.get("calls", 0)),
                    "custom" if r.get("is_custom") else "default",
                )
            console.print(table)
    except httpx.HTTPError as exc:
        console.print(f"[red]❌ Request failed: {exc}[/red]")


@app.command()
def route(
    task_type: str = typer.Argument(..., help="Task: chat|code|research|vision|reasoning|swarm|os"),
    provider_id: str = typer.Argument(..., help="Provider ID to route this task to."),
    model: str = typer.Argument(..., help="Model name for this task."),
):
    """Bind a task type to a specific provider and model."""
    try:
        with httpx.Client(timeout=10.0, headers=_get_headers()) as client:
            resp = client.put(
                f"{API_URL}/providers/routing/{task_type}",
                json={"provider_id": provider_id, "model": model},
            )
            if resp.status_code != 200:
                console.print(f"[red]Error {resp.status_code}: {resp.text}[/red]")
                return
            console.print(
                f"[green]✅ Routed [bold]{task_type}[/bold] -> {provider_id} / {model}[/green]"
            )
    except httpx.HTTPError as exc:
        console.print(f"[red]❌ Request failed: {exc}[/red]")


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  TUI (full-screen Codex/OpenCode-style panel)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
@app.command()
def tui(
    model: str = typer.Option(settings.default_model, help="Initial model to use."),
    mode: str = typer.Option("chat", help="Initial mode: chat, agent, or swarm."),
    session: str = typer.Option("tui-session", help="Session ID for memory."),
    api_url: str = typer.Option(API_URL, help="Kimiko API base URL (ending in /v1)."),
):
    """Launch the full-screen interactive Kimiko TUI chat panel."""
    try:
        from kimiko.interface.tui import KimikoTUI
    except ImportError as exc:
        console.print(f"[red]Error: TUI dependencies not installed ({exc}).[/red]")
        console.print('[yellow]Run: pip install -e ".[tui]"[/yellow]')
        raise typer.Exit(code=1) from exc

    tui_app = KimikoTUI(
        api_url=api_url,
        headers=_get_headers(),
        model=model,
        mode=mode,
        session_id=session,
    )
    tui_app.run()


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  OS AGENT (Ctrl+Space assistant)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
@app.command()
def os_agent():
    """Start the background OS Assistant (Ctrl+Space to summon)."""
    console.print(Panel(
        "[bold cyan]🚀 Kimiko OS Assistant[/bold cyan]\n"
        "[dim]Running in background. Press [bold white]Ctrl+Space[/bold white] to summon Kimiko anywhere.[/dim]\n"
        "[dim]Press Ctrl+C in this terminal to stop.[/dim]",
        border_style="cyan",
        box=box.DOUBLE,
    ))

    try:
        from kimiko.os.assistant import HotkeyManager
        manager = HotkeyManager()
        manager.start()
    except ImportError as e:
        console.print(f"[red]Error: OS dependencies not found ({e}).[/red]")
        console.print(
            "[yellow]Run: pip install -e \".[os]\" "
            "(keyboard, mss, pyperclip, pygetwindow, Pillow, psutil, "
            "opencv-python, pytesseract, uiautomation, pywinauto)[/yellow]"
        )
    except KeyboardInterrupt:
        console.print("\n[dim]Stopping OS Assistant...[/dim]")


def main():
    app()


if __name__ == "__main__":
    main()
