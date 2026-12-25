export type MCPTransport = "http" | "sse" | "stdio";

export interface MCPServerInfo {
    id: string;
    name: string;
    transport: MCPTransport;
    url: string | null;
    header_keys: string[];
    has_headers: boolean;
    command: string | null;
    args: string[];
    env_keys: string[];
    has_env: boolean;
    description: string;
    enabled: boolean;
}

export interface MCPTestResult {
    server_id: string;
    ok: boolean;
    status_code: number | null;
    latency_ms: number;
    detail: string | null;
    error: string | null;
}

async function fetchWithTimeout(
    input: RequestInfo | URL,
    init: RequestInit = {},
    timeoutMs = 15_000
): Promise<Response> {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    try {
        return await fetch(input, { ...init, signal: controller.signal });
    } finally {
        clearTimeout(timer);
    }
}

async function readError(resp: Response): Promise<string> {
    try {
        const data = await resp.json();
        if (typeof data?.detail === "string") return data.detail;
        if (Array.isArray(data?.detail)) {
            const parts = data.detail
                .map((item: { loc?: unknown[]; msg?: string }) => {
                    const field = Array.isArray(item.loc)
                        ? item.loc[item.loc.length - 1]
                        : undefined;
                    return field ? `${String(field)}: ${item.msg ?? "invalid"}` : item.msg;
                })
                .filter(Boolean);
            if (parts.length > 0) return parts.join("; ");
        }
    } catch {
        // Ignore parse failures.
    }
    return `Request failed (${resp.status})`;
}

export async function listMCPServers(): Promise<{ servers: MCPServerInfo[] }> {
    const resp = await fetchWithTimeout("/api/v1/mcp", { cache: "no-store" });
    if (!resp.ok) throw new Error(await readError(resp));
    return resp.json();
}

export async function upsertMCPServer(
    id: string,
    payload: {
        name: string;
        transport: MCPTransport;
        url?: string | null;
        headers?: Record<string, string>;
        command?: string | null;
        args?: string[];
        env?: Record<string, string>;
        description?: string;
        enabled: boolean;
    }
): Promise<MCPServerInfo> {
    const resp = await fetchWithTimeout(`/api/v1/mcp/${encodeURIComponent(id)}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
    });
    if (!resp.ok) throw new Error(await readError(resp));
    return resp.json();
}

export async function toggleMCPServer(id: string, enabled?: boolean): Promise<MCPServerInfo> {
    const resp = await fetchWithTimeout(`/api/v1/mcp/${encodeURIComponent(id)}/toggle`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled: enabled ?? null }),
    });
    if (!resp.ok) throw new Error(await readError(resp));
    return resp.json();
}

export async function deleteMCPServer(id: string): Promise<{ deleted: string }> {
    const resp = await fetchWithTimeout(`/api/v1/mcp/${encodeURIComponent(id)}`, {
        method: "DELETE",
    });
    if (!resp.ok) throw new Error(await readError(resp));
    return resp.json();
}

export async function testMCPServer(id: string): Promise<MCPTestResult> {
    const resp = await fetchWithTimeout(`/api/v1/mcp/${encodeURIComponent(id)}/test`, {
        method: "POST",
    });
    if (!resp.ok) throw new Error(await readError(resp));
    return resp.json();
}
