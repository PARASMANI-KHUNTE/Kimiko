# 🐳 Deployment & Setup

Kimiko is orchestrated using Docker Compose (`docker-compose.yml`) with dedicated `backend/` and `frontend/` build contexts.

## 💻 Hardware Requirements

- **Minimum**: 16 GB RAM, modern multi-core CPU.
- **Recommended**: NVIDIA GPU with 6 GB+ VRAM (e.g., RTX 3060 / 4050 or higher).
- **Storage**: ~20 GB for Docker images and local LLM/voice models.

---

## 🛠️ Quick Start

### 1. Prerequisites
- Docker & Docker Compose
- NVIDIA Container Toolkit (for local GPU acceleration)

### 2. Environment Configuration
Copy `.env.example` to `.env` in the repository root and configure your secrets and any optional cloud provider keys (`OPENAI_API_KEY`, `OPENROUTER_API_KEY`, `NVIDIA_API_KEY`, `OPENCODE_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `GROQ_API_KEY`, `DEEPSEEK_API_KEY`, `TOGETHER_API_KEY`, `MISTRAL_API_KEY`).

For production, set:
```env
KIMIKO_ENV=production
KIMIKO_API_SECRET_KEY=<strong-unique-random-secret>
KIMIKO_AUTO_CREATE_SCHEMA=false
```

### 3. Launch the Stack
```bash
docker compose up -d --build
```

---

## 🏗️ Services Overview

- **`kimiko-migrate`**: One-shot job running `alembic upgrade head` against PostgreSQL before the API starts.
- **`kimiko-api`**: FastAPI application (`./backend/Dockerfile`) exposing port `8000` and mounting persistent state at `/var/lib/kimiko` (`providers.json`, `mcp_servers.json`, `plugin_state.json`).
- **`kimiko-worker`**: Celery background worker (fact extraction, document indexing).
- **`kimiko-web`**: Next.js 16 dashboard (`./frontend/`) on port `3000`.
- **`ollama`** *(optional)*: Containerized LLM runtime behind `--profile docker-ollama`. By default, Kimiko connects to Ollama running on the host (`http://host.docker.internal:11434`).
- **`qdrant`**: Vector database for semantic search (`6333`/`6334`).
- **`postgres`**: PostgreSQL 16 relational store (`5432`).
- **`redis`**: Redis 7 cache, rate limiter, and Celery broker (`6379`).

---

## 🗄️ Database Migrations

In development (`KIMIKO_AUTO_CREATE_SCHEMA=true`), missing tables are bootstrapped at startup and a local default user is seeded (`username: default`, UUID `11111111-1111-1111-1111-111111111111`).

In production, startup schema creation is forced off and Alembic is the sole schema authority:
```bash
cd backend
alembic upgrade head
```

Current migration chain (`backend/alembic/versions/`):
1. `5f8a1c2d3e4b_initial_core_tables.py`
2. `904f1b76fdd3_add_userfact.py`
3. `b7c9d1e2f3a4_add_hot_path_indexes.py`
4. `c8d4e5f6a7b8_add_api_key_lookup_hash.py`
5. `d1e2f3a4b5c6_align_desc_and_hashed_fact_indexes.py`

---

## 🖥️ Web Dashboard (`frontend/`)

The Next.js dashboard proxies API requests through server-side route handlers so credentials never reach the browser:

| Frontend path | Backend path |
| --- | --- |
| `/health` | `/health` |
| `/api/metrics` | `/metrics` (Prometheus) |
| `/api/v1/:path*` | `/v1/:path*` (injects `KIMIKO_API_KEY` server-side) |

Override the backend origin with `KIMIKO_API_URL` (default `http://localhost:8000`).

```bash
cd frontend
npm install
npm run build && npm start   # production
# or: npm run dev            # development with hot reload
```

---

## 🔄 Model Initialization

By default, Compose points `KIMIKO_OLLAMA_BASE_URL` at your host Ollama instance (`http://host.docker.internal:11434`). To run Ollama inside Docker instead:
```bash
docker compose --profile docker-ollama up -d
```
And set `KIMIKO_DOCKER_OLLAMA_BASE_URL=http://ollama:11434` in `.env`.

### Recommended models for 6 GB VRAM / 16 GB RAM

| Purpose | Model | Download | Notes |
| --- | --- | --- | --- |
| Chat, reasoning, code, tools, vision | `qwen3.5:4b` | ~3.3 GB | Default. Multimodal, 256K context, thinking mode |
| Embeddings | `embeddinggemma-2:270m` | ~304 MB | 768-d, multilingual + code, 8K context |
| Quality upgrade (optional) | `qwen3.5:9b` | ~6.6 GB | Needs partial CPU offload on 6 GB |
| Code/agent upgrade (optional) | `mimo-v2.6:9b` | ~6.6 GB | Qwen3.5-9B fine-tune for code and agent workflows |

Pull defaults on the host:
```bash
ollama pull qwen3.5:4b
ollama pull embeddinggemma-2:270m
```

```env
KIMIKO_DEFAULT_MODEL=qwen3.5:4b
KIMIKO_EMBEDDING_MODEL=embeddinggemma-2:270m
KIMIKO_VECTOR_SIZE=768
```

> **Switching embedding models?** Vectors from different models are incompatible. Recreate the `memories` collection in Qdrant so it matches the new dimension.
