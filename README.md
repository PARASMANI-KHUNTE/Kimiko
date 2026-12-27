# 🏯 Kimiko AI — Local-First Multimodal AI Agent Platform
[![CI Pipeline](https://github.com/PARASMANI-KHUNTE/Kimiko/actions/workflows/ci.yml/badge.svg)](https://github.com/PARASMANI-KHUNTE/Kimiko/actions/workflows/ci.yml)
[![Python Version](https://img.shields.io/badge/Python-3.11%2B-blue.svg)](https://python.org)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115%2B-009688.svg)](https://fastapi.tiangolo.com/)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

## 1. Executive Summary
Kimiko AI is a **local-first, multimodal, and extensible AI agent platform**. It is designed to run sophisticated AI agents on consumer-grade hardware (such as laptops with RTX GPUs) while maintaining deep, personalized memory through a three-tier storage system (PostgreSQL facts, Qdrant semantic vectors, and Redis session cache). The platform is modular, allowing for easy expansion through a dynamic plugin ecosystem.

---

## ⚡ 2-Minute Quickstart (Verify It Works)

### 1. Run Automated Unit & Schema Tests
Verify schemas, intent classification, memory extraction, and performance primitives:
```bash
# Set python path and run pytest
export PYTHONPATH=src
pytest tests/test_schemas.py tests/test_perf_primitives.py tests/test_core.py -v
```
*Result: 53+ automated tests pass out of the box with zero cloud API keys needed.*

### 2. Start Full Stack via Docker
```bash
# Launch PostgreSQL, Qdrant Vector DB, Redis, and Kimiko API
docker compose up -d

# Open Interactive Swagger API Docs:
# http://localhost:8000/docs
```

### 3. Production Schema Migration
In production, Alembic is the sole schema authority. Set `KIMIKO_ENV=production` and `KIMIKO_AUTO_CREATE_SCHEMA=false`. Apply migrations:

```bash
alembic upgrade head
```

In development, the API bootstraps missing tables at startup via `Base.metadata.create_all` and seeds a local default user (username `default`, UUID `11111111-1111-1111-1111-111111111111`). This is controlled by `KIMIKO_AUTO_CREATE_SCHEMA` (default `true` in development).

- **Dev**: `KIMIKO_AUTO_CREATE_SCHEMA=true` (default) — tables auto-created on startup.
- **Prod**: `KIMIKO_AUTO_CREATE_SCHEMA=false` — run `alembic upgrade head` after deployment.

See the [deployment docs](docs/deployment.md) for the full migration chain and [hardware requirements](docs/HARDWARE_REQUIREMENTS.md) for VRAM presets and tuning.

---

## 2. Core Technology Stack

### Backend
- **Language**: Python 3.11+
- **Web Framework**: FastAPI (Asynchronous, high-performance)
- **Agent Orchestration**: LangGraph & LangChain (For stateful, multi-step agent logic)
- **AI Models**: 
  - **Ollama**: Local model runner (serving Qwen 3.5 multimodal & EmbeddingGemma 2)
  - **Whisper**: Speech-to-Text (STT)
  - **Piper**: Text-to-Speech (TTS)
- **Task Queue**: Celery with Redis (For background fact extraction and maintenance)

### Frontend
- **Framework**: Next.js (React 19)
- **Styling**: Tailwind CSS 4.0
- **Language**: TypeScript

### Data & Infrastructure
- **PostgreSQL**: Long-term structured data (User identities, preferences, facts)
- **Qdrant**: Vector database for semantic search (Retrieval Augmented Generation - RAG)
- **Redis**: High-speed cache for recent conversation history and message broker.
- **Docker**: Containerization and orchestration.

---

## 3. System Architecture

Kimiko follows a **Modular Pipeline** design. Every request flows through a series of dedicated engines:

```mermaid
graph TD
    A[User Request] --> B{Modality?}
    B -- Voice --> C[Whisper STT]
    B -- Image --> D[Vision Engine]
    B -- Text --> E[Intent Classifier]
    
    C --> E
    D --> E
    
    E --> F[Retrieval Engine]
    
    subgraph MemoryLayer [Memory & RAG]
        F --> G[(PostgreSQL Facts)]
        F --> H[(Qdrant Semantic)]
        F --> I[Redis History]
    end
    
    G & H & I --> J[Context Builder]
    J --> K[Model Router]
    
    subgraph Inference [Hybrid Routing]
        K -- Critical/Private --> L[Local Ollama]
        K -- Complex/Heavy --> M[Remote API]
    end
    
    L & M --> N[LangGraph Agent]
    
    subgraph AgentLoop [ReAct Loop]
        N --> O{Need Tool?}
        O -- Yes --> P[Tool Executor]
        P --> Q[Internal Tools / Plugins]
        Q --> N
        O -- No --> R[Final Answer]
    end
    
    R --> S[Streaming Engine]
    S --> T[User Response]
```

**Schema note**: The diagram above illustrates the dev flow where `Base.metadata.create_all` bootstraps tables on first start. In production, set `KIMIKO_ENV=production` and `KIMIKO_AUTO_CREATE_SCHEMA=false`, then run `alembic upgrade head` to apply the migration chain (`5f8a1c2d3e4b` → `904f1b76fdd3` → `b7c9d1e2f3a4`). The migrations are idempotent and safe to re-run.

### Key Subsystems:
1.  **Memory Manager**: Mimics human recall with three tiers (Short, Middle, Long term).
2.  **Fact Evolution Cycle**: A background process that extracts structured facts from text and applies "forgetting" (exponential decay) to keep memory relevant.
3.  **Model Scheduler**: Manages VRAM by swapping models in/out of the GPU based on use.
4.  **Plugin Engine**: Dynamically registers new tools into the agent's reasoning loop.

---

## 4. Folder-by-Folder Breakdown

### Root Directory
- `Dockerfile` & `docker-compose.yml`: Orchestration for the entire stack.
- `pyproject.toml`: Backend dependencies and Python environment setup.
- `alembic/`: Database migration scripts for PostgreSQL.
- `docs/`: In-depth documentation for architecture, memory, and plugins.

### Backend (`src/kimiko/`)
- `agents/`: The "brain". Contains the LangGraph engine (`engine.py`) and agent prompts.
- `api/`: REST and WebSocket endpoints. `v1/` contains versioned routes for chat, memory, and plugins.
- `core/`: Core internal logic, including the model router and hardware scheduler.
- `db/`: Database configuration and SQLAlchemy models.
- `memory/`: The memory system.
    - `fact_extraction.py`: AI-powered logic to learn about the user.
    - `semantic.py`: Interface for Qdrant (vector search).
    - `short_term.py`: Redis-based history management.
- `plugins/`: The extension layer. `installed/` includes the active plugins.
- `services/`: Implementation of core features like vision and voice processing.
- `workers/`: Celery task definitions for background processing.

### Frontend (`web/`)
- `src/app/`: Next.js App Router structure.
    - `/agent`: The main chat interface.
    - `/memory`: Dashboard to visualize what Kimiko knows.
    - `/metrics`: System performance and VRAM monitoring.
    - `/plugins`: UI for enabling/disabling extensions.
- `src/components/`: Reusable UI elements (Chat bubbles, Sidebar, etc.).

---

## 🚀 Quick Start (Complete App)

To start everything (AI Engines, Databases, Backend, and Frontend) in one go:

```powershell
# 1. Start all containers
docker-compose up -d --build

# 2. Wait 30 seconds, then start the OS Assistant service
python -m kimiko.os.assistant
```

---

## 🛠️ Technical Stack Breakdown

Kimiko is powered by a robust and modern stack designed for high-performance AI orchestration:

### 1. AI / Machine Learning Core
*   **onnxruntime**: Efficient machine learning model execution.
*   **ctranslate2**: High-performance inference engine for transformers.
*   **tokenizers**: Fast HuggingFace tokenization.
*   **huggingface-hub**: Model and dataset management.
*   **numpy**: Numerical computing backbone.
*   **sympy / mpmath**: Symbolic and high-precision math.

### 2. LLM / Agent Framework
*   **langgraph**: Core framework for agent workflows.
*   **langgraph-sdk / utilities**: Workflow state and checkpointing.
*   **langchain-core**: LLM pipeline utilities.
*   **langsmith**: Debugging and monitoring.

### 3. Vector Database & Retrieval
*   **qdrant-client**: Interface for the Qdrant semantic memory layer.

### 4. Backend / API Framework
*   **fastapi**: Modern async Python API.
*   **starlette / uvicorn**: ASGI toolkit and server.
*   **sse-starlette**: Real-time streaming responses.
*   **httpx**: Async HTTP communication.

### 5. Task Queue / Background Workers
*   **celery**: Distributed task management.
*   **redis**: In-memory message broker and caching.

### 6. Database / Persistence
*   **sqlalchemy**: Database ORM.
*   **asyncpg**: Async PostgreSQL driver.
*   **alembic**: Database migrations.

### 7. Authentication & Security
*   **jose / cryptography**: JWT and secure encryption.
*   **bcrypt / passlib**: Password hashing.

### 8. Computer Vision / Media
*   **opencv-python**: Computer vision toolkit (UI detection).
*   **Pillow / pytesseract**: Image processing and OCR.
*   **av**: Video processing.

### 9. Speech & Audio AI
*   **faster-whisper**: High-speed Speech-to-Text.
*   **piper-tts**: Near-instant Text-to-Speech.

### 10. OS Automation
*   **pywinauto / uiautomation**: Windows UI and accessibility control.
*   **python-xlib**: Linux GUI interaction.

### 11. CLI / Developer Tools
*   **typer / click**: CLI framework for agent interaction.
*   **rich**: Enhanced terminal visualization.

### 12. Performance & Infrastructure
*   **uvloop**: Optimized async event loop.
*   **websockets**: Low-latency communication.
*   **watchfiles**: Reactive file monitoring.

---

## 🏗️ The Big Picture

```mermaid
graph TD
    A[Vision + Speech] --> B[LLM / Agent Layer - LangGraph]
    B --> C[Memory Layer]
    C --> D[Redis - Short-term]
    C --> E[Qdrant - Semantic]
    C --> F[PostgreSQL - Long-term]
    B --> G[Automation Layer]
    G --> H[FastAPI Backend]
    H --> I[Celery Workers]
```

---

## 5. Setup and Running

### Prerequisites
- **Docker & Docker Compose**
- **NVIDIA GPU** (Recommended 6GB+ VRAM)

### Step-by-Step Installation
1.  **Clone the Repo**:
    ```bash
    git clone <repo_url>
    cd Kimiko
    ```
2.  **Configure Environment**:
    - Copy `.env.example` to `.env`.
    - Edit `.env` to set passwords and API keys (if using remote providers).
### Option 1: The Complete App (Docker - Recommended)
This starts the API, worker, PostgreSQL, Qdrant, and Redis in a single command.
Kimiko uses the Ollama installation on your host by default, so GPU support works
out of the box.

1.  **Launch Infrastructure**:
    ```powershell
    docker-compose up -d --build
    ```
2.  **Prepare Models** (run on the host):
    ```bash
    ollama pull qwen3.5:4b
    ollama pull embeddinggemma-2:270m
    ```
    `qwen3.5:4b` handles chat, reasoning, code, tools, and images; the 270M
    embedding model provides 768-d vectors for memory search.

    To run Ollama inside Docker instead, enable the profile and set
    `KIMIKO_DOCKER_OLLAMA_BASE_URL=http://ollama:11434`:
    ```powershell
    docker compose --profile docker-ollama up -d
    ```
3.  **Access the Dashboard**:
    - **Backend API**: `http://localhost:8000/docs` (Swagger)
    - **Frontend UI**: `http://localhost:3000`

### Option 2: Manual Component Startup (Local Development)
If you want to run components separately for development:

#### A. Backend API (FastAPI)
```powershell
# From the project root
pip install -e .
uvicorn kimiko.main:app --reload --port 8000
```

#### B. Frontend Dashboard (Next.js)
```powershell
cd web
npm install
npm run dev
```

#### C. OS Assistant Overlay (Electron)
To use the Ctrl+Space overlay, you need both the background service and the UI:
1.  **Terminal 1 (Backend Service)**:
    ```powershell
    python -m kimiko.os.assistant
    ```
2.  **Terminal 2 (Electron UI)**:
    ```powershell
    cd src/kimiko/os/ui-electron
    npm install
    npm start
    ```

> The local bridge requires a session token and rejects browser origins. When
> the assistant launches the UI with Ctrl+Space it injects the token
> automatically. If you start both processes manually, set the same
> `KIMIKO_OS_BRIDGE_TOKEN` value in both terminals before launching them.
> Extra browser origins can be allowed with a comma-separated
> `KIMIKO_OS_ALLOWED_ORIGINS` value (default: Electron/`file://` only).

#### D. Running the CLI Tool
To use the `kimiko` command from your terminal, verify it's installed in editable mode:
```powershell
# Run once from project root
pip install -e .

# Then use the tool:
kimiko status
kimiko chat
```

---

## 6. Configuration & Security Model

### Key Environment Variables (`.env`)
| Variable | Default | Purpose |
| --- | --- | --- |
| `KIMIKO_ENV` | `development` | Runtime mode (`development` or `production`). |
| `KIMIKO_API_SECRET_KEY` | `change-me-in-production` | Master API bearer token; production rejects the default value. |
| `KIMIKO_AUTO_CREATE_SCHEMA` | `true` | Auto-create missing tables & seed `default` user on startup (forced `false` in production). |
| `KIMIKO_OLLAMA_BASE_URL` | `http://127.0.0.1:11434` | Ollama host endpoint (`KIMIKO_DOCKER_OLLAMA_BASE_URL` for Docker). |
| `KIMIKO_DEFAULT_MODEL` | `qwen3.5:4b` | Primary multimodal chat/agent/vision model. |
| `KIMIKO_EMBEDDING_MODEL` | `embeddinggemma-2:270m` | 768-d embedding model for semantic memory. |
| `KIMIKO_OS_BRIDGE_TOKEN` | *(auto-generated)* | Shared bearer token for the local OS bridge service. |
| `KIMIKO_OS_ALLOWED_ORIGINS` | `file://` / Electron | Comma-separated extra CORS origins for the OS bridge. |

### Security Model
- **API Authentication**: Protected routes validate `Authorization: Bearer <token>` against `KIMIKO_API_SECRET_KEY` (constant-time comparison) or bcrypt-hashed keys in PostgreSQL (`api_keys`), cached in Redis by full SHA-256 token hash. In `development`, unauthenticated requests fall back to `dev-user`.
- **Web Dashboard Proxy**: The Next.js UI forwards `/api/v1/*` requests through a server-side route (`web/src/app/api/v1/[...path]/route.ts`) that injects `KIMIKO_API_KEY` server-side so credentials never reach the browser.
- **Rate Limiting & Uploads**: Redis sliding-window Lua scripts enforce per-IP RPM, hourly agent step budgets, and per-request token limits; document uploads use server-generated temp paths and audio uploads enforce size caps.
- **OS Bridge Isolation**: Local OS bridge requests require `KIMIKO_OS_BRIDGE_TOKEN` and reject unauthorized browser origins; terminal actions require explicit approval bound to server secrets.

---

## 7. Development Workflow
- **Adding a Plugin**: Create a new module in `src/kimiko/plugins/installed/` following the `base.py` interface.
- **Database Changes**: Modify models in `src/kimiko/db/models/` and run `alembic revision --autogenerate`.
- **Testing**: Run `pytest` from the root directory to execute the automated test suite.
