# Kimiko Project Structure

```text
Kimiko/
├── alembic/                 # Database migrations
├── benchmarks/              # Performance benchmarks
├── docs/                    # Architecture docs & archived status notes
│   └── archive/             # Historical progress & review docs
├── infra/                   # Infrastructure assets
│   └── ollama/
│       └── Modelfile        # Custom Ollama model definition
├── scripts/                 # One-command installers & tooling
│   ├── install.ps1          # Windows PowerShell installer + provider setup
│   └── install.sh           # macOS/Linux installer + provider setup
├── src/kimiko/              # Backend package (FastAPI)
│   ├── agents/              # LangGraph ReAct agent engine & state
│   ├── api/                 # v1 REST/SSE routers & middleware
│   ├── core/                # Orchestrator, ranking, streaming, token manager
│   ├── db/                  # Postgres, Redis, Qdrant clients & bootstrap
│   ├── interface/           # CLI (`kimiko`)
│   ├── memory/              # Short-term, long-term, semantic, facts, docs
│   ├── models/              # SQLAlchemy ORM & Pydantic schemas
│   ├── observability/       # Metrics & GPU monitor
│   ├── os/                  # Host OS bridge & Electron UI
│   ├── plugins/             # Dynamic plugin manager & runner
│   ├── services/            # LLM, ProviderRegistry, embeddings, voice, vision
│   ├── tools/               # Agent tools (terminal, filesystem, search, etc.)
│   └── workers/             # Celery async background tasks
├── tests/                   # Unit & regression test suite
├── web/                     # Next.js App Router dashboard
│   └── src/app/providers/   # AI provider configuration & live switching UI
├── Dockerfile               # API/worker container image
├── docker-compose.yml       # Local/prod multi-service orchestration
├── pyproject.toml           # Python packaging & dependencies
└── README.md                # Project overview & quickstart
```
