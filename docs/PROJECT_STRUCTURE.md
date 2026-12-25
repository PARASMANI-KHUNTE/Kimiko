# Kimiko Project Structure

```text
Kimiko/
├── backend/                 # Everything backend in one place (FastAPI)
│   ├── alembic/             # Database migrations
│   ├── benchmarks/          # Performance benchmarks
│   ├── src/kimiko/          # Application source code
│   │   ├── agents/          # LangGraph ReAct agent engine & state
│   │   ├── api/             # v1 REST/SSE routers & middleware
│   │   ├── core/            # Orchestrator, ranking, streaming, token manager
│   │   ├── db/              # Postgres, Redis, Qdrant clients & bootstrap
│   │   ├── interface/       # CLI (`kimiko`)
│   │   ├── memory/          # Short-term, long-term, semantic, facts, docs
│   │   ├── models/          # SQLAlchemy ORM & Pydantic schemas
│   │   ├── observability/   # Metrics & GPU monitor
│   │   ├── os/              # Host OS bridge & Electron UI
│   │   ├── plugins/         # Dynamic plugin manager & runner
│   │   ├── services/        # LLM, ProviderRegistry, embeddings, voice, vision
│   │   ├── tools/           # Agent tools (terminal, filesystem, search, etc.)
│   │   └── workers/         # Celery async background tasks
│   ├── tests/               # Unit & regression test suite
│   ├── alembic.ini          # Alembic configuration
│   ├── Dockerfile           # Backend API/worker container image
│   └── pyproject.toml       # Python packaging & dependencies
├── frontend/                # Next.js App Router dashboard
│   └── src/app/providers/   # AI provider configuration & live switching UI
├── infra/                   # Infrastructure assets
│   └── ollama/
│       └── Modelfile        # Custom Ollama model definition
├── scripts/                 # One-command installers & tooling
│   ├── install.ps1          # Windows PowerShell installer + provider setup
│   └── install.sh           # macOS/Linux installer + provider setup
├── docs/                    # Architecture docs & archived notes
│   └── PROJECT_STRUCTURE.md
├── docker-compose.yml       # Multi-service orchestration
└── README.md                # Project overview & quickstart
```
