# 🏗️ Kimiko Architecture

Kimiko uses a **modular, feature-flagged architecture** so clients, AI providers, tools, MCP servers, and plugins can be added or toggled without cascading changes across the core runtime.

## 🔄 High-Level Request Flow

```mermaid
graph TD
    subgraph Clients [Unified Clients]
        WEB[Web Dashboard - Next.js]
        TUI[Full-Screen TUI - kimiko tui]
        CLI[CLI - kimiko]
        DESK[Desktop Popup - Electron + Whisper]
    end

    DESK --> BRIDGE[Local OS Bridge 127.0.0.1:8001]
    WEB & TUI & CLI & BRIDGE --> API[FastAPI /v1/*]

    API --> FEAT[features.py Feature Manifest]
    FEAT --> ORCH[RequestOrchestrator]

    ORCH --> MEM[Memory Manager]
    subgraph MemoryLayer [Three-Tier Memory]
        MEM --> REDIS[(Redis - Short-Term)]
        MEM --> QDRANT[(Qdrant - Semantic RAG)]
        MEM --> PG[(PostgreSQL - Facts & Auth)]
    end

    ORCH --> LLM[DynamicLLMService]
    LLM --> PROV[ProviderRegistry]
    LLM --> ROUTE[TaskRoutingRegistry + Counters]

    ORCH --> EXEC{Execution Mode}
    EXEC -- Chat --> STREAM[SSE Streaming Engine]
    EXEC -- Agent --> REACT[LangGraph ReAct Engine]
    EXEC -- Swarm --> DAG[Swarm Orchestrator DAG]

    REACT & DAG --> TOOLS[Scoped Tools / Plugins / MCP]
    TOOLS -- Approval-Gated --> BRIDGE
```

---

## 🧩 Core Subsystems

### 1. Declarative Feature Manifest (`backend/src/kimiko/features.py`)
`FEATURE_MANIFEST` registers every v1 router module. Optional subsystems (`audio`, `plugins`, `mcp`, `analytics`) are gated by `Settings` flags (`enable_voice`, `enable_plugins`, `enable_mcp`, `enable_analytics`), while `enable_swarm` and `enable_os_tools` gate orchestration and OS capabilities.

### 2. Request Orchestrator (`backend/src/kimiko/core/orchestrator.py`)
Coordinates memory retrieval, vision preprocessing, model scheduling (`ModelScheduler`), single-agent ReAct execution (`AgentEngine`), multi-agent swarm runs (`SwarmOrchestrator`), and response grounding (`core/grounding.py`).

### 3. Memory System
A hybrid three-tier store scoped by `user_id`:
- **PostgreSQL (`FactStore`)**: Structured identities, preferences, and extracted facts with confidence scoring and decay.
- **Qdrant (`SemanticMemory`)**: Document chunks and memory embeddings for semantic RAG.
- **Redis (`ShortTermMemory`)**: Recent conversation history, rate-limit buckets, and Celery broker.

### 4. Pluggable Providers & Task-Based Routing
- **`ProviderRegistry`** (`services/provider_registry.py`): Manages local (`ollama`, `lmstudio`) and cloud (`openai`, `anthropic`, `gemini`, `openrouter`, `nvidia`, `opencode`, `groq`, `together`, `deepseek`, `mistral`, plus custom OpenAI-compatible) providers with atomic JSON persistence, SSRF URL validation, and redacted keys/errors.
- **`TaskRoutingRegistry`** (`services/task_router.py`): Binds task classes (`chat`, `code`, `research`, `vision`, `reasoning`, `swarm`, `os`) to `(provider_id, model)` pairs with optional fallback providers and persistent usage counters (`calls`, `last_used_at`). Exposed via `/v1/providers/routing*`, Web `/providers`, CLI (`kimiko routing`, `kimiko route`), and TUI (`/route`).

### 5. Single-Agent ReAct & Multi-Agent Swarm (DAG)
- **Single Agent (`agents/engine.py`)**: Streams thoughts, tool calls, observations, and final answers over SSE.
- **Swarm Orchestrator (`agents/swarm.py`)**: Decomposes complex goals into a DAG of specialist subtasks (`agents/roles.py`) backed by `SharedContext` blackboard and `AgentContextManager` (`agents/context.py`). Runs independent nodes concurrently with scoped tool registries and supports an optional verification pass (`verify=True`) to reduce hallucinations.

### 6. MCP Registry & Dynamic Plugins
- **MCP Registry (`services/mcp_registry.py`)**: Persists and tests external Model Context Protocol server entries (`/v1/mcp`, Web `/mcp`).
- **Plugin Manager (`plugins/`)**: Dynamically loads Python plugins implementing `PluginBase`, namespacing every tool under `kimiko_plugin.<name>` and tracking immutable capabilities and state.

### 7. Local OS Bridge & Desktop Assistant (`backend/src/kimiko/os/`)
- Exposes a loopback-only HTTP bridge (`127.0.0.1:8001`) paired with the Electron `Ctrl+Space` popup (`ui-electron/index.html`).
- Provides screen context (`screen_context.py` using OCR + Windows UI Automation), live thinking status (`GET /thinking`), mode switching (`chat`/`agent`/`swarm`), and Whisper voice transcription (`POST /voice/transcribe`).

---

## 🔒 Security & Isolation
- **Channel-Separated OS Approvals**: `AGENT_TOKEN` may queue actions and poll non-secret status (`GET /approval/status/{id}`), while `UI_TOKEN` is required for `/approval/pending`, `/approval/queue`, `/approval/confirm`, and `/approval/deny`. Agents cannot read `confirm_token` or self-approve actions.
- **PowerShell Hardening**: Opt-in via `KIMIKO_OS_ENABLE_POWERSHELL=true`. Uses PowerShell AST risk classification, escapes invisible/bidirectional Unicode, binds approvals atomically to `payload_hash` (including referenced `.py` file hashes), bans "remember approval", and terminates child process trees with Windows Job Objects.
- **Tenant & Key Isolation**: Database and Qdrant queries are scoped by `user_id`; Next.js proxies `/api/v1/*` server-side so `KIMIKO_API_KEY` stays off the browser.
- **Namespaced Extensions**: Plugin tools are prefixed under `kimiko_plugin.<name>` so extensions cannot shadow core tools.
