export type ProviderType = "ollama" | "openai_compat" | "anthropic" | "gemini";

export interface ProviderInfo {
    id: string;
    name: string;
    type: ProviderType;
    base_url: string;
    default_model: string;
    has_api_key: boolean;
    enabled: boolean;
    active: boolean;
}

export interface ProvidersResponse {
    active: {
        provider_id: string;
        model: string;
        provider: ProviderInfo | null;
    };
    providers: ProviderInfo[];
}

export interface ProviderTestResult {
    provider_id: string;
    ok: boolean;
    status_code: number | null;
    latency_ms: number;
    error: string | null;
}

const REQUEST_TIMEOUT_MS = 15_000;

async function fetchWithTimeout(
    input: RequestInfo | URL,
    init: RequestInit = {},
    timeoutMs = REQUEST_TIMEOUT_MS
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
        if (typeof data?.message === "string") return data.message;
    } catch {
        // Ignore parse failures.
    }
    return `Request failed (${resp.status}${resp.statusText ? ` ${resp.statusText}` : ""})`;
}

export async function listProviders(): Promise<ProvidersResponse> {
    const resp = await fetchWithTimeout("/api/v1/providers", { cache: "no-store" });
    if (!resp.ok) throw new Error(await readError(resp));
    return resp.json();
}

export async function upsertProvider(
    id: string,
    payload: {
        name: string;
        type: ProviderType;
        base_url: string;
        default_model: string;
        api_key?: string | null;
        clear_api_key?: boolean;
        enabled: boolean;
    }
): Promise<ProviderInfo> {
    const resp = await fetchWithTimeout(`/api/v1/providers/${encodeURIComponent(id)}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
    });
    if (!resp.ok) throw new Error(await readError(resp));
    return resp.json();
}

export async function deleteProvider(id: string): Promise<{ deleted: string }> {
    const resp = await fetchWithTimeout(`/api/v1/providers/${encodeURIComponent(id)}`, {
        method: "DELETE",
    });
    if (!resp.ok) throw new Error(await readError(resp));
    return resp.json();
}

export async function switchActiveProvider(
    provider_id: string,
    model?: string
): Promise<ProvidersResponse["active"]> {
    const resp = await fetchWithTimeout("/api/v1/providers/active", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ provider_id, model: model || undefined }),
    });
    if (!resp.ok) throw new Error(await readError(resp));
    return resp.json();
}

export async function testProvider(id: string): Promise<ProviderTestResult> {
    const resp = await fetchWithTimeout(`/api/v1/providers/${encodeURIComponent(id)}/test`, {
        method: "POST",
    });
    if (!resp.ok) throw new Error(await readError(resp));
    return resp.json();
}
