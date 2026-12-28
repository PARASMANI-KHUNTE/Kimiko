# Kimiko Web Dashboard 🏯

Next.js 16 (App Router, React 19, TypeScript, Tailwind CSS 4) dashboard for the Kimiko AI platform.

## Pages & Features
- **💬 Chat (`/`)**: Real-time streaming conversation with image attachments and model selection.
- **🤖 Agent & Swarm (`/agent`)**: Switch between **Single Agent** (ReAct) and **Swarm (DAG)** multi-agent execution with an optional verification pass for lower hallucination.
- **⚡ Providers & Task Routing (`/providers`)**: Configure local/cloud AI providers (presets for Ollama, OpenAI, Anthropic, Gemini, OpenRouter, NVIDIA NIM, OpenCode, Groq, Together, DeepSeek, Mistral, LM Studio), test latency, switch active default, and configure **task-based routing rules & live call counters** (`TaskRoutingPanel`).
- **🔌 MCP Servers (`/mcp`)**: Register, toggle, test, and delete Model Context Protocol servers.
- **🧠 Memory (`/memory`)**: Explore stored facts and learned user preferences.
- **🧩 Plugins (`/plugins`)**: Inspect installed plugins, capabilities, and toggle state.
- **📊 Metrics (`/metrics`)**: Live system health and Prometheus service monitoring.

## Getting Started

1. **Install dependencies**:
   ```bash
   npm install
   ```

2. **Configure Environment**:
   Create `.env.local` in `frontend/` with the backend origin and private API credential:
   ```bash
   KIMIKO_API_URL=http://localhost:8000
   KIMIKO_API_KEY=<same value as backend KIMIKO_API_SECRET_KEY>
   ```
   The key is read only by the server-side proxy (`/api/v1/[...path]`) and must never use a `NEXT_PUBLIC_` prefix.

3. **Run checks & build**:
   ```bash
   npm run lint
   npm test
   npm run build
   ```

4. **Run in development**:
   ```bash
   npm run dev
   ```

The dashboard will be available at `http://localhost:3000`.
