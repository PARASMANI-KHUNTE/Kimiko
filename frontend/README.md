# Kimiko Web Dashboard 🏯

A premium Next.js dashboard for the Kimiko AI platform.

## Features
- **💬 Chat**: Real-time conversation with multiple model support.
- **🤖 Agent**: Multi-step reasoning trace and task execution.
- **🧠 Memory**: Explore stored facts and learned user preferences.
- **🔌 Plugins**: View installed plugins and their capabilities.
- **📊 Metrics**: Live system health and service monitoring.

## Getting Started

1. **Install dependencies**:
   ```bash
   npm install
   ```

2. **Configure Environment**:
   Create `.env.local` with the backend origin and the private API credential:
   ```bash
   KIMIKO_API_URL=http://localhost:8000
   KIMIKO_API_KEY=<same value as backend KIMIKO_API_SECRET_KEY>
   ```
   The key is read only by the server-side proxy (`/api/v1/*`) and must never
   use a `NEXT_PUBLIC_` prefix. Requests from the browser do not contain it.

3. **Run in development**:
   ```bash
   npm run dev
   ```

4. **Build for production**:
   ```bash
   npm run build
   ```

The dashboard will be available at `http://localhost:3000`.
