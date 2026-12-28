# Kimiko Project Structure

```text
Kimiko/
├── backend/                     # FastAPI backend, agents, OS bridge, CLI & TUI
│   ├── alembic/                 # Database migrations (versions/)
│   ├── benchmarks/              # Performance benchmarks
│   ├── src/kimiko/              # Application source package
│   │   ├── agents/              # LangGraph ReAct engine, parser, roles, context & DAG swarm
│   │   │   ├── context.py       # AgentContextManager & SharedContext blackboard
│   │   │   ├── engine.py        # Single-agent ReAct loop & streaming
│   │   │   ├── parser.py        # Structured action/tool call parser
│   │   │   ├── roles.py         # Specialist swarm role definitions
│   │   │   └── swarm.py         # Multi-agent DAG orchestrator & verifier
│   │   ├── api/                 # Top-level router, deps, middleware & v1 routes
│   │   │   ├── middleware/      # Auth (API key / RBAC) & Redis sliding-window rate limiter
│   │   │   └── v1/              # agent, analytics, audio, chat, documents, mcp, memory, models, plugins, providers
│   │   ├── core/                # Orchestrator, grounding, JSON store, paths, scheduler, streaming
│   │   ├── db/                  # PostgreSQL, Redis & Qdrant clients + bootstrap
│   │   ├── interface/           # CLI (`cli.py`), Textual TUI (`tui.py`), async client (`tui_client.py`)
│   │   ├── memory/              # Short-term (Redis), long-term (Postgres), semantic (Qdrant), facts, docs
│   │   ├── models/              # SQLAlchemy ORM models & Pydantic schemas
│   │   ├── observability/       # Prometheus metrics & GPU monitor
│   │   ├── os/                  # Local OS bridge, AST PowerShell runner, OCR/UI context & Electron popup
│   │   │   ├── assistant.py     # HTTP bridge (127.0.0.1:8001), hotkey manager & query/voice/thinking endpoints
│   │   │   ├── automation_executor.py
│   │   │   ├── command_executor.py
│   │   │   ├── powershell_executor.py  # AST risk classifier, Job Object cleanup, payload hashing
│   │   │   ├── screen_context.py       # OCR (pytesseract) & Windows UI tree capture
│   │   │   └── ui-electron/     # Floating Ctrl+Space popup (chat, agent/swarm mode, thinking bar, Whisper mic)
│   │   ├── plugins/             # Dynamic plugin manager & runtime isolation
│   │   ├── services/            # DynamicLLMService, ProviderRegistry, TaskRoutingRegistry, MCPRegistry, Voice/Vision, OSBridgeClient
│   │   ├── tools/               # Built-in tools (filesystem, search, OS bridge, etc.)
│   │   ├── workers/             # Celery async background tasks
│   │   ├── config.py            # Pydantic Settings & feature flags
│   │   ├── contracts.py         # Shared cross-layer protocols/contracts
│   │   ├── features.py          # Declarative feature-module router manifest
│   │   └── main.py              # FastAPI app entrypoint
│   ├── tests/                   # Unit, security, contract, TUI & integration tests
│   ├── alembic.ini              # Alembic configuration
│   ├── Dockerfile               # Backend API/worker container image
│   └── pyproject.toml           # Packaging, scripts & optional extras ([tui], [os], [dev])
├── frontend/                    # Next.js 16 App Router dashboard (TypeScript + Tailwind CSS 4)
│   └── src/
│       ├── app/                 # Pages: /, /agent, /providers, /mcp, /memory, /plugins, /metrics, /api/v1/[...path], /api/metrics, /health
│       ├── components/          # Reusable UI (Sidebar, PageHeader, TaskRoutingPanel, icons)
│       ├── hooks/               # Custom React hooks (useImageAttachments, etc.)
│       └── lib/                 # Shared helpers (http, sse, proxy, features, api, providers, mcp)
├── infra/                       # Infrastructure assets
│   └── ollama/
│       └── Modelfile            # Custom Ollama model definition
├── scripts/                     # One-command installers & tooling
│   ├── install.ps1              # Windows PowerShell installer + provider setup
│   └── install.sh               # macOS/Linux installer + provider setup
├── docs/                        # Architecture, API, deployment & hardware docs
│   └── archive/                 # Historical progress/status logs
├── .github/workflows/           # GitHub Actions CI pipeline
├── docker-compose.yml           # Full-stack Compose orchestration
├── .env.example                 # Environment variable template
└── README.md                    # Project overview & quickstart
```
