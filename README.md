# 🏯 Kimiko AI — Local-First Multimodal AI Agent Platform
[![CI Pipeline](https://github.com/PARASMANI-KHUNTE/Kimiko/actions/workflows/ci.yml/badge.svg)](https://github.com/PARASMANI-KHUNTE/Kimiko/actions/workflows/ci.yml)
[![Python Version](https://img.shields.io/badge/Python-3.11%2B-blue.svg)](https://python.org)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115%2B-009688.svg)](https://fastapi.tiangolo.com/)
[![Next.js](https://img.shields.io/badge/Next.js-16-black.svg)](https://nextjs.org/)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](backend/pyproject.toml)

## 1. Executive Summary
Kimiko AI is a **local-first, multimodal, multi-agent AI platform** designed to run on consumer hardware (e.g., laptops with 6 GB+ RTX GPUs) while seamlessly switching to cloud providers whenever needed.

It combines:
- **Floating Desktop Assistant** (`Ctrl+Space` Electron popup) with **live AI thinking indicator**, **chat / agent / swarm mode selector**, and **Whisper push-to-talk voice input**.
- **Three Unified Clients** sharing one FastAPI backend: **Full-Screen Terminal UI (`kimiko tui`)**, **Next.js Web Dashboard (`frontend/`)**, and **Desktop OS Assistant (`kimiko os-agent`)**.
- **Multi-Agent Swarm (DAG) Orchestration** with specialist roles, shared blackboard context, scoped tools, and optional verification/grounding passes for lower hallucination on complex tasks.
- **Approval-Gated Windows Desktop Control** with separate `AGENT_TOKEN` / `UI_TOKEN` channels, AST-based PowerShell risk classification, payload hash binding, and Job Object process cleanup.
- **Pluggable AI Providers & Task-Based Routing** supporting Ollama, OpenAI, Anthropic, Gemini, OpenRouter, NVIDIA NIM, OpenCode, Groq, Together, DeepSeek, Mistral, LM Studio, and custom OpenAI-compatible endpoints — plus per-task routing rules and live call counters (`chat`, `code`, `research`, `vision`, `reasoning`, `swarm`, `os`).
- **Three-Tier Memory** (PostgreSQL structured facts, Qdrant semantic vectors, Redis session cache), **MCP Server Registry**, and a **Dynamic Plugin System**.

---

## ⚡ 2-Minute Quickstart

### 1. Run Backend Unit & Architecture Tests
```bash
cd backend
# Windows PowerShell
$env:PYTHONPATH = "src"
pytest -m "not integration" -v

# macOS / Linux
PYTHONPATH=src pytest -m "not integration" -v
```

### 2. Start the Full Stack via Docker Compose
```bash
cp .env.example .env
# Launch PostgreSQL, Qdrant, Redis, migrations, API, Celery worker, and Next.js dashboard
docker compose up -d --build
```
- **API Swagger Docs**: `http://localhost:8000/docs`
- **Web Dashboard**: `http://localhost:3000`
- **Health Check**: `http://localhost:8000/health`

Pull the default local Ollama models on your host:
```bash
ollama pull qwen3.5:4b
ollama pull embeddinggemma-2:270m
```
Or run Ollama inside Docker using the optional profile:
```bash
docker compose --profile docker-ollama up -d
```

### 3. Production Schema Migration
In production (`KIMIKO_ENV=production`), `KIMIKO_AUTO_CREATE_SCHEMA` is forced `false` and Alembic is the sole schema authority (also automated via the `kimiko-migrate` Compose service):
```bash
cd backend
alembic upgrade head
```

See [deployment.md](docs/deployment.md) for the full migration chain and [HARDWARE_REQUIREMENTS.md](docs/HARDWARE_REQUIREMENTS.md) for VRAM presets and tuning.

---

## 2. Core Technology Stack

| Layer | Technologies |
| --- | --- |
| **Backend API** | Python 3.11+, FastAPI, Uvicorn, SSE (`sse-starlette`), WebSockets, Pydantic v2, Structlog, Prometheus |
| **Agents & Swarm** | LangGraph, LangChain Core, custom DAG Swarm Orchestrator, `SharedContext` blackboard, `AgentContextManager`, lexical grounding checks |
| **AI Providers** | Ollama (local default `qwen3.5:4b` & `embeddinggemma-2:270m`), OpenAI, Anthropic, Google Gemini, OpenRouter, NVIDIA NIM, OpenCode, Groq, Together, DeepSeek, Mistral, LM Studio, custom OpenAI-compatible |
| **Voice & Vision** | `faster-whisper` (STT), `piper-tts` (TTS), OpenCV, Pillow, `pytesseract` (OCR), `uiautomation` / `pywinauto` |
| **Memory & Workers** | PostgreSQL (`SQLAlchemy` async + `asyncpg` + `Alembic`), Qdrant, Redis, Celery |
| **Web Dashboard** | Next.js 16 (App Router, React 19), TypeScript, Tailwind CSS 4, Vitest, ESLint |
| **CLI / TUI / Desktop** | Typer, Rich, Textual (`[tui]` extra), Electron (`backend/src/kimiko/os/ui-electron/`), local HTTP OS bridge (`127.0.0.1:8001`) |

---

## 3. System Architecture

```mermaid
graph TD
    subgraph Clients [Unified Clients]
        UI[Web Dashboard - Next.js]
        TUI[Terminal TUI - kimiko tui]
        CLI[CLI - kimiko]
        OSUI[Desktop Popup - Electron + Whisper]
    end

    OSUI --> BRIDGE[OS Bridge 127.0.0.1:8001]
    UI & TUI & CLI & BRIDGE --> API[FastAPI Backend /v1/*]

    subgraph Core [Modular Feature Manifest]
        API --> FEAT[features.py Flag-Gated Routers]
        FEAT --> ORCH[RequestOrchestrator]
    end

    ORCH --> MEM[(Memory: Redis + Qdrant + Postgres)]
    ORCH --> PROV[ProviderRegistry + TaskRoutingRegistry]
    ORCH --> AGENT[ReAct Agent & DAG Swarm Orchestrator]
    AGENT --> TOOLS[Tools / Plugins / MCP Registry]
    TOOLS -- Approval-Gated --> BRIDGE
```

Key architectural highlights:
- **Declarative Feature Modules** (`backend/src/kimiko/features.py`): Optional API routers (`audio`, `plugins`, `mcp`, `analytics`) and runtime features (`enable_swarm`, `enable_os_tools`) are toggled via `Settings` flags without cascading edits.
- **Pluggable Providers & Task Routing**: `ProviderRegistry` manages configured cloud/local providers with SSRF validation and redacted error handling. `TaskRoutingRegistry` maps task classes (`chat`, `code`, `research`, `vision`, `reasoning`, `swarm`, `os`) to `(provider_id, model)` pairs with fallback targets and persistent call counters.
- **Multi-Agent Swarm**: Plans parallel DAG subtasks across specialist roles with scoped tool access and optional verification (`verify=True`) to cut hallucinations.

See [architecture.md](docs/architecture.md) and [PROJECT_STRUCTURE.md](docs/PROJECT_STRUCTURE.md) for the full design and directory tree.

---

## 4. Interfaces & Commands

### A. CLI & Full-Screen TUI (`kimiko`)
Install the backend package with optional TUI and OS extras:
```bash
cd backend
pip install -e ".[tui,os,dev]"
```

| Command | Description |
| --- | --- |
| `kimiko status` | Check backend health and service status |
| `kimiko ask "<prompt>"` | Stream a one-shot chat response |
| `kimiko chat` | Simple line-based interactive chat |
| `kimiko tui` | Launch the full-screen Codex/OpenCode-style Textual TUI (`chat`, `agent`, `swarm` modes) |
| `kimiko providers` | List configured AI providers and active default |
| `kimiko use-provider <id> [--model <m>]` | Switch the active default AI provider (and optional model) |
| `kimiko routing` | View task-based routing rules and live call counters |
| `kimiko route <task> <provider_id> <model>` | Bind a task type (`chat\|code\|research\|vision\|reasoning\|swarm\|os`) to a provider/model |
| `kimiko memory` | Explore stored user facts |
| `kimiko plugins` | List loaded plugins and capabilities |
| `kimiko os-agent` | Start the `Ctrl+Space` desktop OS Assistant and local bridge |

Inside `kimiko tui`, use slash commands (`/mode chat|agent|swarm`, `/model`, `/verify on|off`, `/providers`, `/provider <id> [model]`, `/route [task] [provider_id] [model]`, `/models`, `/memory`, `/plugins`, `/approve`, `/deny`, `/clear`, `/help`) and shortcuts (`Ctrl+B` sidebar, `Ctrl+M` cycle mode, `Esc` stop stream, `Ctrl+L` clear).

### B. Web Dashboard (`frontend/`)
```bash
cd frontend
npm install
npm run dev   # http://localhost:3000
```
Pages: `/` (overview/chat), `/agent` (Single Agent & Swarm DAG toggle + verify option), `/providers` (provider cards, presets, test & **Task-Based Routing panel**), `/mcp` (MCP server registry), `/memory`, `/plugins`, `/metrics`.

### C. Desktop Popup & OS Assistant (`Ctrl+Space`)
```bash
# Terminal 1: Start background OS bridge & hotkey listener (auto-launches Electron on Ctrl+Space)
kimiko os-agent

# Terminal 2 (optional manual Electron dev launch)
cd backend/src/kimiko/os/ui-electron
npm install
npm start
```
The popup provides a **live thinking indicator** (`GET /thinking`), **mode switcher** (`Chat` / `Agent` / `Swarm` with `verify=True`), and **Whisper voice button** (`POST /voice/transcribe`).

> **Note**: When launched via `Ctrl+Space`, the assistant injects the UI approval token automatically. For manual dual-terminal launches, set matching `KIMIKO_OS_BRIDGE_TOKEN` values in both terminals.

---

## 5. Configuration & Security Model

### Key Environment Variables (`.env`)
| Variable | Default | Purpose |
| --- | --- | --- |
| `KIMIKO_ENV` | `development` | Runtime mode (`development` or `production`). |
| `KIMIKO_API_SECRET_KEY` | `change-me-in-production` | Master API key; production rejects the default value. |
| `KIMIKO_AUTO_CREATE_SCHEMA` | `true` | Auto-create tables & seed `default` user in dev (forced `false` in prod). |
| `KIMIKO_OLLAMA_BASE_URL` | `http://127.0.0.1:11434` | Local Ollama endpoint (`KIMIKO_DOCKER_OLLAMA_BASE_URL` in Compose). |
| `KIMIKO_DEFAULT_MODEL` | `qwen3.5:4b` | Default multimodal chat/agent/vision model. |
| `KIMIKO_EMBEDDING_MODEL` | `embeddinggemma-2:270m` | 768-d embedding model for Qdrant semantic search. |
| `KIMIKO_ENABLE_VOICE` / `PLUGINS` / `MCP` / `ANALYTICS` / `SWARM` / `OS_TOOLS` | `true` | Feature flags controlling modular API routers and capabilities. |
| `KIMIKO_OS_ENABLE_POWERSHELL` | `false` | Opt-in gate for AST-classified PowerShell execution through the OS bridge. |
| `KIMIKO_OS_POWERSHELL_TIMEOUT` | `300` | Maximum timeout in seconds for PowerShell actions. |
| `KIMIKO_OS_BRIDGE_TOKEN` / `AGENT_TOKEN` / `UI_TOKEN` | *(auto-generated)* | Separate bridge channels preventing agents from self-approving OS actions. |
| `KIMIKO_OS_ALLOWED_ORIGINS` | `file://` / Electron | Extra comma-separated CORS origins allowed by the local OS bridge. |

### Security Highlights
- **API Auth**: Constant-time check against `KIMIKO_API_SECRET_KEY` or bcrypt-hashed keys in PostgreSQL (`api_keys`) cached in Redis by SHA-256 hash. Admin-only mutations cover providers, routing rules, MCP servers, plugins, and OS approval actions.
- **Browser Proxy Isolation**: The Next.js dashboard forwards `/api/v1/*` via a server-side route handler (`frontend/src/app/api/v1/[...path]/route.ts`) so `KIMIKO_API_KEY` never reaches the browser.
- **Provider SSRF Protection**: `ProviderRegistry` validates base URLs (blocking `file://`, metadata endpoints, etc.) and redacts API keys from responses and error messages.
- **OS Bridge Approval Separation**: `AGENT_TOKEN` can queue actions and poll non-secret status (`GET /approval/status/{id}`), while `UI_TOKEN` is strictly required for `/approval/pending`, `/approval/queue`, `/approval/confirm`, and `/approval/deny`. PowerShell execution requires payload hash verification, disables "remember approval", and cleans up child processes with Windows Job Objects.

---

## 6. Documentation Index
- [Project Structure](docs/PROJECT_STRUCTURE.md)
- [Architecture](docs/architecture.md)
- [API Reference](docs/api_reference.md)
- [Deployment & Migrations](docs/deployment.md)
- [Hardware Requirements](docs/HARDWARE_REQUIREMENTS.md)
- [Memory System](docs/memory_system.md)
- [Multimodal (Voice & Vision)](docs/multimodal.md)
- [Plugins](docs/plugins.md)
- [Performance](docs/performance.md)
- [Web Dashboard README](frontend/README.md)

---

## 7. Development & Verification Workflow
- **Backend lint / typecheck / tests**:
  ```bash
  ruff check backend/src/ backend/tests/
  cd backend && PYTHONPATH=src pytest -m "not integration" -v
  ```
- **Frontend lint / tests / build**:
  ```bash
  cd frontend && npm run lint && npm test && npm run build
  ```
- **Database changes**: Edit models in `backend/src/kimiko/models/` and generate a migration from `backend/` with `alembic revision --autogenerate`.
- **Adding a Plugin**: Place a module under `backend/src/kimiko/plugins/installed/` implementing `PluginBase` (modules are loaded under `kimiko_plugin.<name>` and tools are namespaced by plugin name).
