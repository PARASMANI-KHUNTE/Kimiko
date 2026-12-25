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

async function readError(resp: Response): Promise<string> {
    try {
        const data = await resp.json();
        if (typeof data?.detail === "string") return data.detail;
    } catch {
        // Ignore parse failures.
    }
    return `Request failed (${resp.status})`;
}

export async function listProviders(): Promise<ProvidersResponse> {
    const resp = await fetch("/api/v1/providers", { cache: "no-store" });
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
        enabled: boolean;
    }
): Promise<ProviderInfo> {
    const resp = await fetch(`/api/v1/providers/${encodeURIComponent(id)}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
    });
    if (!resp.ok) throw new Error(await readError(resp));
    return resp.json();
}

export async function switchActiveProvider(
    provider_id: string,
    model?: string
): Promise<ProvidersResponse["active"]> {
    const resp = await fetch("/api/v1/providers/active", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ provider_id, model: model || undefined }),
    });
    if (!resp.ok) throw new Error(await readError(resp));
    return resp.json();
}

export async function testProvider(id: string): Promise<ProviderTestResult> {
    const resp = await fetch(`/api/v1/providers/${encodeURIComponent(id)}/test`, {
        method: "POST",
    });
    if (!resp.ok) throw new Error(await readError(resp));
    return resp.json();
}
