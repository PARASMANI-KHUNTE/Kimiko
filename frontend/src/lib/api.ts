const API_BASE = ""; // Always use relative paths for the server-side proxy
const JSON_HEADERS = { "Content-Type": "application/json" };

export interface ChatResponse {
    id: string;
    message: {
        role: "system" | "user" | "assistant";
        content: string;
    };
    model: string;
    intent?: string | null;
    session_id?: string;
    usage?: {
        prompt_tokens: number;
        completion_tokens: number;
        total_tokens: number;
    } | null;
    created_at?: string;
}

export interface ChatMessage {
    role: "user" | "assistant";
    content: string;
    timestamp?: string;
}

export interface ModelEntry {
    id: string;
    name: string;
    type: string;
    available: boolean;
}

export interface Fact {
    id?: string;
    category: string;
    fact: string;
    confidence: number;
    importance?: number;
    source?: string;
}

export interface MemoryItem {
    id: string;
    user_id: string;
    text: string;
    tags: string[];
    memory_type: string;
    importance: number;
    created_at: string;
}

export interface SemanticSearchResult {
    text: string;
    score: number;
    point_id: string;
    source?: string;
    metadata: {
        tags?: string[];
        type?: string;
        timestamp?: number;
        importance?: number;
        source?: string | null;
        memory_id?: string | null;
    };
}

export interface DocumentRecord {
    document_name: string;
    chunk_count: number;
    tags: string[];
    uploaded_at: number | null;
}

export interface Plugin {
    name: string;
    version: string;
    author: string;
    description?: string;
    capabilities: string[];
    enabled?: boolean;
    tools?: string[];
}

export interface ToolActivityEntry {
    timestamp: string;
    tool: string;
    arguments: Record<string, unknown>;
    duration_ms: number;
    status: string;
    error_preview?: string | null;
}

/** Read a useful error message out of a failed response. */
async function describeError(resp: Response): Promise<string> {
    try {
        const data = await resp.json();
        if (typeof data?.detail === "string") return data.detail;
        if (Array.isArray(data?.detail)) {
            const msgs = data.detail
                .map((item: { loc?: unknown[]; msg?: string }) => {
                    const loc = Array.isArray(item?.loc) ? item.loc.join(".") : "";
                    return loc && item?.msg ? `${loc}: ${item.msg}` : item?.msg;
                })
                .filter(Boolean);
            if (msgs.length > 0) return msgs.join("; ");
        }
        if (typeof data?.message === "string") return data.message;
    } catch {
        // Fall through to the status line below.
    }
    return `Request failed (${resp.status} ${resp.statusText})`;
}

/**
 * Fetch with an optional timeout. A caller-provided signal still wins, so
 * cancellation (e.g. "Stop generating") keeps working.
 */
async function fetchWithTimeout(
    input: RequestInfo | URL,
    init: RequestInit = {},
    timeoutMs = 15_000
): Promise<Response> {
    const controller = new AbortController();
    const external = init.signal;
    const onAbort = () => controller.abort();
    if (external?.aborted) {
        controller.abort();
    } else {
        external?.addEventListener("abort", onAbort);
    }

    const timer = setTimeout(() => controller.abort(), timeoutMs);
    try {
        return await fetch(input, { ...init, signal: controller.signal });
    } finally {
        clearTimeout(timer);
        external?.removeEventListener("abort", onAbort);
    }
}

export async function sendChat(
    message: string,
    model: string = "qwen3.5:4b",
    sessionId: string = "web-session"
): Promise<ChatResponse> {
    const resp = await fetchWithTimeout(`${API_BASE}/api/v1/chat`, {
        method: "POST",
        headers: JSON_HEADERS,
        body: JSON.stringify({ message, model, session_id: sessionId }),
    });

    if (!resp.ok) throw new Error(await describeError(resp));
    return resp.json();
}

export async function getChatHistory(sessionId: string): Promise<ChatMessage[]> {
    try {
        const resp = await fetchWithTimeout(
            `${API_BASE}/api/v1/chat/history/${encodeURIComponent(sessionId)}`,
            { headers: JSON_HEADERS }
        );
        if (!resp.ok) return [];
        const data = await resp.json();
        return Array.isArray(data.messages) ? (data.messages as ChatMessage[]) : [];
    } catch {
        return [];
    }
}

export async function getModels(): Promise<ModelEntry[]> {
    try {
        const resp = await fetchWithTimeout(`${API_BASE}/api/v1/models/catalog`, { headers: JSON_HEADERS });
        if (!resp.ok) return [];
        const data = await resp.json();
        return Array.isArray(data.models) ? (data.models as ModelEntry[]) : [];
    } catch {
        return [];
    }
}

export async function getFacts(userId: string = "default"): Promise<Fact[]> {
    const resp = await fetchWithTimeout(
        `${API_BASE}/api/v1/memory/facts?user_id=${encodeURIComponent(userId)}`,
        { headers: JSON_HEADERS }
    );
    if (!resp.ok) throw new Error(await describeError(resp));
    const data = await resp.json();
    return Array.isArray(data.facts) ? (data.facts as Fact[]) : [];
}

export async function getMemories(
    userId: string = "default",
    memoryType?: string,
    limit: number = 50
): Promise<MemoryItem[]> {
    const params = new URLSearchParams({ limit: String(limit) });
    if (memoryType) params.set("memory_type", memoryType);
    const resp = await fetchWithTimeout(
        `${API_BASE}/api/v1/memory/${encodeURIComponent(userId)}?${params.toString()}`,
        { headers: JSON_HEADERS }
    );
    if (!resp.ok) throw new Error(await describeError(resp));
    const data = await resp.json();
    return Array.isArray(data) ? (data as MemoryItem[]) : [];
}

export async function createMemory(payload: {
    user_id?: string;
    text: string;
    tags?: string[];
    memory_type?: string;
    importance?: number;
}): Promise<{ id: string; status: string }> {
    const resp = await fetchWithTimeout(`${API_BASE}/api/v1/memory`, {
        method: "POST",
        headers: JSON_HEADERS,
        body: JSON.stringify({
            user_id: payload.user_id ?? "default",
            text: payload.text,
            tags: payload.tags ?? [],
            memory_type: payload.memory_type ?? "general",
            importance: payload.importance ?? 0.7,
        }),
    });
    if (!resp.ok) throw new Error(await describeError(resp));
    return resp.json();
}

export async function deleteMemory(memoryId: string): Promise<void> {
    const resp = await fetchWithTimeout(
        `${API_BASE}/api/v1/memory/${encodeURIComponent(memoryId)}`,
        { method: "DELETE", headers: JSON_HEADERS }
    );
    if (!resp.ok) throw new Error(await describeError(resp));
}

export async function searchMemories(
    query: string,
    userId: string = "default",
    topK: number = 10
): Promise<SemanticSearchResult[]> {
    const resp = await fetchWithTimeout(`${API_BASE}/api/v1/memory/search`, {
        method: "POST",
        headers: JSON_HEADERS,
        body: JSON.stringify({ user_id: userId, query, top_k: topK }),
    });
    if (!resp.ok) throw new Error(await describeError(resp));
    const data = await resp.json();
    return Array.isArray(data) ? (data as SemanticSearchResult[]) : [];
}

export async function listDocuments(userId: string = "default"): Promise<DocumentRecord[]> {
    const resp = await fetchWithTimeout(
        `${API_BASE}/api/v1/documents?user_id=${encodeURIComponent(userId)}`,
        { headers: JSON_HEADERS }
    );
    if (!resp.ok) throw new Error(await describeError(resp));
    const data = await resp.json();
    return Array.isArray(data.documents) ? (data.documents as DocumentRecord[]) : [];
}

export async function uploadDocument(
    file: File,
    tags?: string,
    userId: string = "default"
): Promise<{ status: string; document_name: string; chunks_indexed: number }> {
    const form = new FormData();
    form.append("user_id", userId);
    form.append("file", file);
    if (tags && tags.trim()) form.append("tags", tags.trim());
    const resp = await fetchWithTimeout(
        `${API_BASE}/api/v1/documents/upload`,
        { method: "POST", body: form },
        60_000
    );
    if (!resp.ok) throw new Error(await describeError(resp));
    return resp.json();
}

export async function deleteDocument(
    documentName: string,
    userId: string = "default"
): Promise<{ status: string; document_name: string; chunks_deleted: number }> {
    const resp = await fetchWithTimeout(
        `${API_BASE}/api/v1/documents/${encodeURIComponent(documentName)}?user_id=${encodeURIComponent(userId)}`,
        { method: "DELETE", headers: JSON_HEADERS }
    );
    if (!resp.ok) throw new Error(await describeError(resp));
    return resp.json();
}

export async function getPlugins(): Promise<Plugin[]> {
    const resp = await fetchWithTimeout(`${API_BASE}/api/v1/plugins`, { headers: JSON_HEADERS });
    if (!resp.ok) throw new Error(await describeError(resp));
    const data = await resp.json();
    return Array.isArray(data.plugins) ? (data.plugins as Plugin[]) : [];
}

export async function togglePlugin(name: string, enabled?: boolean): Promise<Plugin> {
    const resp = await fetchWithTimeout(
        `${API_BASE}/api/v1/plugins/${encodeURIComponent(name)}/toggle`,
        {
            method: "POST",
            headers: JSON_HEADERS,
            body: JSON.stringify(enabled === undefined ? {} : { enabled }),
        }
    );
    if (!resp.ok) throw new Error(await describeError(resp));
    return resp.json();
}

export async function reloadPlugins(): Promise<{
    status: string;
    plugins: Plugin[];
    count: number;
}> {
    const resp = await fetchWithTimeout(`${API_BASE}/api/v1/plugins/reload`, {
        method: "POST",
        headers: JSON_HEADERS,
    });
    if (!resp.ok) throw new Error(await describeError(resp));
    return resp.json();
}

export async function getToolActivity(limit: number = 25): Promise<ToolActivityEntry[]> {
    try {
        const resp = await fetchWithTimeout(
            `${API_BASE}/api/v1/agent/activity?limit=${limit}`,
            { headers: JSON_HEADERS }
        );
        if (!resp.ok) return [];
        const data = await resp.json();
        return Array.isArray(data.activity) ? (data.activity as ToolActivityEntry[]) : [];
    } catch {
        return [];
    }
}

type ParsedSse =
    | { token: string }
    | { done: true }
    | { error: string }
    | null;

/**
 * Parse one SSE event block (the text between blank lines).
 *
 * The backend sends frames like:
 *   data: {"event":"token","data":"Hel"}
 *
 * Older/OpenAI-compatible frames (`choices[0].delta.content`) are supported
 * too, and `[DONE]` terminates the stream.
 */
function parseSsePayload(payload: string): ParsedSse {
    if (payload === "[DONE]") return { done: true };

    try {
        const obj = JSON.parse(payload);

        if (obj?.event === "token") {
            return typeof obj.data === "string" && obj.data.length > 0
                ? { token: obj.data }
                : null;
        }
        if (obj?.event === "done") return { done: true };
        if (obj?.event === "error") {
            return { error: typeof obj.data === "string" ? obj.data : "Stream error" };
        }

        const delta = obj?.choices?.[0]?.delta?.content;
        if (typeof delta === "string" && delta.length > 0) return { token: delta };

        return null;
    } catch {
        // Ignore keep-alives / malformed frames instead of killing the stream.
        return null;
    }
}

async function* readSsePayloads(resp: Response): AsyncGenerator<string> {
    if (!resp.body) return;

    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    const extractPayloads = (raw: string): string[] => {
        const dataLines = raw
            .split("\n")
            .filter((line) => line.startsWith("data:"))
            .map((line) => line.slice(5).replace(/^ /, ""));
        if (dataLines.length === 0) return [];
        const payload = dataLines.join("\n").trim();
        return payload ? [payload] : [];
    };

    try {
        while (true) {
            const { done, value } = await reader.read();
            if (done) break;

            buffer += decoder.decode(value, { stream: true });
            // Normalise CRLF so a single separator check covers both styles.
            buffer = buffer.replace(/\r\n/g, "\n");

            let boundary = buffer.indexOf("\n\n");
            while (boundary !== -1) {
                const raw = buffer.slice(0, boundary);
                buffer = buffer.slice(boundary + 2);
                for (const payload of extractPayloads(raw)) {
                    yield payload;
                }
                boundary = buffer.indexOf("\n\n");
            }
        }

        // Flush whichever bytes are still pending in the decoder.
        buffer += decoder.decode();
        if (buffer.trim()) {
            for (const payload of extractPayloads(buffer)) {
                yield payload;
            }
        }
    } finally {
        reader.releaseLock();
    }
}

export async function* streamChat(
    message: string,
    model: string = "qwen3.5:4b",
    sessionId: string = "web-session",
    signal?: AbortSignal,
    images?: string[]
): AsyncGenerator<string> {
    const resp = await fetch(`${API_BASE}/api/v1/chat/stream`, {
        method: "POST",
        headers: JSON_HEADERS,
        body: JSON.stringify({
            message,
            model,
            session_id: sessionId,
            ...(images && images.length > 0 ? { images } : {}),
        }),
        signal,
    });

    if (!resp.ok) throw new Error(await describeError(resp));

    let sawDone = false;
    for await (const payload of readSsePayloads(resp)) {
        const event = parseSsePayload(payload);
        if (event && "done" in event) {
            sawDone = true;
            return;
        }
        if (event && "error" in event) throw new Error(event.error);
        if (event && "token" in event) yield event.token;
    }
    if (!sawDone && !signal?.aborted) {
        throw new Error("Stream ended unexpectedly before completion.");
    }
}

export async function getMetrics(): Promise<Record<string, number>> {
    // The dashboard page itself lives at /metrics, so the proxy exposes the
    // Prometheus scrape endpoint at /api/metrics instead.
    const resp = await fetchWithTimeout(`${API_BASE}/api/metrics`);
    if (!resp.ok) throw new Error(await describeError(resp));
    const text = await resp.text();

    const metrics: Record<string, number> = {};
    const lines = text.split("\n");

    for (const line of lines) {
        if (line.startsWith("#") || !line.trim()) continue;

        const match = line.match(
            /^([a-zA-Z_][a-zA-Z0-9_]*)(?:\{.*\})?\s+(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)/
        );
        if (match) {
            const name = match[1];
            const value = parseFloat(match[2]);
            if (!Number.isNaN(value)) {
                // Counters with labels repeat the same name once per label set;
                // sum them so the dashboard shows the true total.
                metrics[name] = (metrics[name] ?? 0) + value;
            }
        }
    }

    return metrics;
}

export async function checkHealth(): Promise<{
    status: string;
    version: string;
    services: Record<string, string>;
}> {
    const resp = await fetchWithTimeout(`${API_BASE}/health`, {}, 8000);
    if (!resp.ok) throw new Error("Offline");
    return resp.json();
}

export interface PendingApproval {
    id: string;
    type: string;
    status: string;
    command?: string;
    path?: string;
    action?: string;
    params?: Record<string, unknown>;
}

export type AgentStreamEvent =
    | { event: "thought"; step?: number; data: string }
    | { event: "tool_call"; step?: number; tool: string; input?: Record<string, unknown> }
    | { event: "observation"; step?: number; tool?: string; data: string }
    | { event: "answer"; data: string; steps?: string[] }
    | { event: "error"; data: string }
    | { event: "done" };

export async function streamAgent(
    goal: string,
    maxSteps: number = 5,
    onEvent: (event: AgentStreamEvent) => void,
    signal?: AbortSignal,
    options?: { sessionId?: string; images?: string[] }
): Promise<void> {
    const resp = await fetch(`${API_BASE}/api/v1/agent/stream`, {
        method: "POST",
        headers: JSON_HEADERS,
        body: JSON.stringify({
            goal,
            max_steps: maxSteps,
            ...(options?.sessionId ? { session_id: options.sessionId } : {}),
            ...(options?.images && options.images.length > 0 ? { images: options.images } : {}),
        }),
        signal,
    });

    if (!resp.ok) throw new Error(await describeError(resp));

    let sawDone = false;
    for await (const payload of readSsePayloads(resp)) {
        if (payload === "[DONE]") {
            sawDone = true;
            onEvent({ event: "done" });
            return;
        }
        let obj: AgentStreamEvent;
        try {
            obj = JSON.parse(payload) as AgentStreamEvent;
        } catch {
            continue;
        }
        if (obj?.event === "error") {
            throw new Error(typeof obj.data === "string" ? obj.data : "Agent stream error");
        }
        if (obj?.event) {
            onEvent(obj);
            if (obj.event === "done") {
                sawDone = true;
                return;
            }
        }
    }
    if (!sawDone && !signal?.aborted) {
        throw new Error("Agent stream ended unexpectedly before completion.");
    }
}

export interface SwarmSubtaskPlan {
    id: string;
    title: string;
    goal: string;
    role: string;
    depends_on: string[];
}

export type SwarmStreamEvent =
    | { event: "plan"; subtasks: SwarmSubtaskPlan[] }
    | { event: "wave_start"; wave: number; task_ids: string[] }
    | { event: "subtask_start"; task_id: string; title: string; role: string; depends_on: string[] }
    | {
        event: "subtask_done";
        task_id: string;
        title: string;
        role: string;
        status: string;
        output: string;
        steps: string[];
        duration_ms: number;
        error?: string | null;
    }
    | { event: "synthesis"; data: string }
    | { event: "verification"; note: string }
    | { event: "answer"; data: string; steps?: string[] }
    | { event: "error"; data: string }
    | { event: "done" };

export async function streamSwarm(
    goal: string,
    options: {
        maxSteps?: number;
        maxSubtasks?: number;
        verify?: boolean;
        sessionId?: string;
        images?: string[];
    },
    onEvent: (event: SwarmStreamEvent) => void,
    signal?: AbortSignal
): Promise<void> {
    const resp = await fetch(`${API_BASE}/api/v1/agent/swarm/stream`, {
        method: "POST",
        headers: JSON_HEADERS,
        body: JSON.stringify({
            goal,
            max_steps: options.maxSteps ?? 4,
            max_subtasks: options.maxSubtasks ?? 5,
            verify: options.verify ?? false,
            ...(options.sessionId ? { session_id: options.sessionId } : {}),
            ...(options.images && options.images.length > 0 ? { images: options.images } : {}),
        }),
        signal,
    });

    if (!resp.ok) throw new Error(await describeError(resp));

    let sawDone = false;
    for await (const payload of readSsePayloads(resp)) {
        if (payload === "[DONE]") {
            sawDone = true;
            onEvent({ event: "done" });
            return;
        }
        let obj: SwarmStreamEvent;
        try {
            obj = JSON.parse(payload) as SwarmStreamEvent;
        } catch {
            continue;
        }
        if (obj?.event === "error") {
            throw new Error(typeof obj.data === "string" ? obj.data : "Swarm stream error");
        }
        if (obj?.event) {
            onEvent(obj);
            if (obj.event === "done") {
                sawDone = true;
                return;
            }
        }
    }
    if (!sawDone && !signal?.aborted) {
        throw new Error("Swarm stream ended unexpectedly before completion.");
    }
}

export async function transcribeAudio(audioBlob: Blob): Promise<string> {
    const form = new FormData();
    form.append("file", audioBlob, "recording.webm");
    const resp = await fetchWithTimeout(`${API_BASE}/api/v1/audio/transcribe`, {
        method: "POST",
        body: form,
    });
    if (!resp.ok) throw new Error(await describeError(resp));
    const data = await resp.json();
    return typeof data?.text === "string" ? data.text : "";
}

export async function synthesizeSpeech(text: string): Promise<Blob> {
    const resp = await fetchWithTimeout(`${API_BASE}/api/v1/audio/synthesize`, {
        method: "POST",
        headers: JSON_HEADERS,
        body: JSON.stringify({ text }),
    });
    if (!resp.ok) throw new Error(await describeError(resp));
    return resp.blob();
}

export async function getPendingApproval(): Promise<{
    pending: PendingApproval | null;
    bridge_available: boolean;
}> {
    try {
        const resp = await fetchWithTimeout(
            `${API_BASE}/api/v1/agent/approvals/pending`,
            { headers: JSON_HEADERS },
            5000
        );
        if (!resp.ok) return { pending: null, bridge_available: false };
        return resp.json();
    } catch {
        return { pending: null, bridge_available: false };
    }
}

export async function confirmApproval(actionId: string): Promise<void> {
    const resp = await fetchWithTimeout(`${API_BASE}/api/v1/agent/approvals/confirm`, {
        method: "POST",
        headers: JSON_HEADERS,
        body: JSON.stringify({ action_id: actionId }),
    });
    if (!resp.ok) throw new Error(await describeError(resp));
}

export async function denyApproval(actionId: string): Promise<void> {
    const resp = await fetchWithTimeout(`${API_BASE}/api/v1/agent/approvals/deny`, {
        method: "POST",
        headers: JSON_HEADERS,
        body: JSON.stringify({ action_id: actionId }),
    });
    if (!resp.ok) throw new Error(await describeError(resp));
}

export async function runAgent(
    goal: string,
    maxSteps: number = 5,
    signal?: AbortSignal
): Promise<{ answer: string; steps: string[] }> {
    const resp = await fetch(`${API_BASE}/api/v1/agent/run`, {
        method: "POST",
        headers: JSON_HEADERS,
        body: JSON.stringify({ goal, max_steps: maxSteps }),
        signal,
    });
    if (!resp.ok) throw new Error(await describeError(resp));
    return resp.json();
}
