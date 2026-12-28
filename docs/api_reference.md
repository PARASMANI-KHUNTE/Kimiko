# 📖 API Reference

All REST and SSE endpoints are served under `/v1` by FastAPI (`http://localhost:8000`). Interactive Swagger docs are available at `http://localhost:8000/docs`.

## System & Observability (Root)
- `GET /health` — Health status for PostgreSQL, Redis, Qdrant, and active LLM provider.
- `GET /metrics` — Prometheus metrics scrape endpoint (proxied at `/api/metrics` in the Web dashboard).
- `GET /dashboard` — Dashboard location metadata.

---

## 💬 Chat (`/v1/chat`)
- `POST /v1/chat` — Send a message (returns `ChatResponse`).
- `POST /v1/chat/stream` — Stream tokens via Server-Sent Events (SSE).
- `GET /v1/chat/history/{session_id}` — Retrieve conversation history for a session.

---

## 🤖 Agent, Swarm & OS Approvals (`/v1/agent`)
- `POST /v1/agent/run` — Execute a single-agent ReAct task (`AgentTaskResponse`).
- `POST /v1/agent/stream` — Stream thoughts, tool calls, observations, and final answer via SSE.
- `GET /v1/agent/activity` — Recent tool execution audit entries (admin only).
- `GET /v1/agent/swarm/roles` — List specialist roles available for swarm orchestration.
- `POST /v1/agent/swarm/run` — Execute a multi-agent DAG swarm task (`goal`, `max_steps`, `max_subtasks`, `verify`).
- `POST /v1/agent/swarm/stream` — Stream live swarm plan, subtask progress, synthesis, and final answer via SSE.
- `GET /v1/agent/approvals/pending` — Proxy pending OS bridge approval (admin only).
- `POST /v1/agent/approvals/confirm` — Confirm a pending OS bridge action (admin only).
- `POST /v1/agent/approvals/deny` — Deny a pending OS bridge action (admin only).

---

## ⚡ AI Providers & Task-Based Routing (`/v1/providers`)
- `GET /v1/providers` — List configured providers and active default.
- `PUT /v1/providers/{provider_id}` — Add or update a provider configuration (admin only).
- `DELETE /v1/providers/{provider_id}` — Delete a custom provider (admin only).
- `POST /v1/providers/active` — Switch the active default provider/model at runtime (admin only).
- `POST /v1/providers/{provider_id}/test` — Test provider connectivity and latency (admin only).
- `GET /v1/providers/routing` — List task-based routing rules (`chat`, `code`, `research`, `vision`, `reasoning`, `swarm`, `os`) and live call counters.
- `PUT /v1/providers/routing/{task_type}` — Assign a `(provider_id, model)` rule and optional fallback to a task type (admin only).
- `DELETE /v1/providers/routing/{task_type}` — Reset a task route back to the active default provider (admin only).
- `POST /v1/providers/routing/resolve` — Resolve which `(provider_id, model)` serves `task_type` (optionally recording a counter increment with `record: true`).

---

## 🔌 MCP Server Registry (`/v1/mcp`)
- `GET /v1/mcp` — List configured MCP servers.
- `PUT /v1/mcp/{server_id}` — Add or update an MCP server configuration (admin only).
- `POST /v1/mcp/{server_id}/toggle` — Enable or disable an MCP server (admin only).
- `DELETE /v1/mcp/{server_id}` — Remove an MCP server (admin only).
- `POST /v1/mcp/{server_id}/test` — Test MCP server connectivity (admin only).

---

## 🧩 Models, Plugins & Analytics
- `GET /v1/models` — List available models (`ModelListResponse`).
- `GET /v1/models/catalog` — Detailed model catalog with availability.
- `GET /v1/models/{model_name}` — Inspect metadata for a single model.
- `GET /v1/plugins` / `GET /v1/plugins/{name}` / `GET /v1/plugins/metrics` — Inspect installed plugins and runtime metrics.
- `POST /v1/plugins/reload` / `POST /v1/plugins/{name}/toggle` — Reload or toggle plugins.
- `GET /v1/analytics` / `DELETE /v1/analytics` — Query or clear usage analytics.

---

## 🔊 Audio (`/v1/audio`)
- `POST /v1/audio/transcribe` — Multipart audio upload transcribed to text via Whisper (`faster-whisper`).
- `POST /v1/audio/synthesize` — Synthesize text to WAV audio stream via Piper TTS.

---

## 🧠 Memory & Documents
- `POST /v1/memory` — Store a memory entry.
- `GET /v1/memory/facts` — Retrieve extracted structured facts (`user_id` query param).
- `GET /v1/memory/{user_id}` — List memories for a user.
- `POST /v1/memory/search` — Semantic vector search via Qdrant.
- `DELETE /v1/memory/{memory_id}` — Delete a memory entry.
- `GET /v1/documents` — List ingested documents.
- `POST /v1/documents/upload` — Upload and index a document into Qdrant (`DocumentIngestResponse`).
- `DELETE /v1/documents/{document_name}` — Delete an ingested document.

---

## 🖥️ Local OS Bridge (`http://127.0.0.1:8001`)
Requires `X-Kimiko-Bridge-Token` (`KIMIKO_OS_BRIDGE_TOKEN` / `AGENT_TOKEN` / `UI_TOKEN`).
- `GET /context`, `GET /context/full`, `GET /system`, `GET /monitors`, `GET /memories`, `GET /history` — Active window, clipboard, OCR/UI elements, processes, monitors, and memory bridge.
- `GET /thinking` — Live AI status/thinking message for the Electron popup.
- `POST /query` — Queue a prompt with optional `mode` (`chat` | `agent` | `swarm`; `swarm` uses `verify=True`).
- `POST /voice/transcribe` — Accept base64 audio (`audio_base64`, `mime_type`) and proxy to `/v1/audio/transcribe`.
- `POST /terminal/run`, `POST /files/write`, `POST /powershell/run`, `POST /automation/run` — Queue approval-gated host actions.
- `GET /approval/status/{action_id}`, `GET /approval/result/{action_id}` — Non-secret status & result polling (safe for `AGENT_TOKEN`).
- `GET /approval/pending`, `GET /approval/queue`, `POST /approval/confirm`, `POST /approval/deny` — Human approval endpoints (`UI_TOKEN` required).
