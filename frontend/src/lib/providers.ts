import { JSON_HEADERS, apiJson } from "./http";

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

export function listProviders(): Promise<ProvidersResponse> {
  return apiJson<ProvidersResponse>("/api/v1/providers", { cache: "no-store" });
}

export function upsertProvider(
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
  return apiJson<ProviderInfo>(`/api/v1/providers/${encodeURIComponent(id)}`, {
    method: "PUT",
    headers: JSON_HEADERS,
    body: JSON.stringify(payload),
  });
}

export function deleteProvider(id: string): Promise<{ deleted: string }> {
  return apiJson<{ deleted: string }>(`/api/v1/providers/${encodeURIComponent(id)}`, {
    method: "DELETE",
  });
}

export function switchActiveProvider(
  provider_id: string,
  model?: string
): Promise<ProvidersResponse["active"]> {
  return apiJson<ProvidersResponse["active"]>("/api/v1/providers/active", {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify({ provider_id, model: model || undefined }),
  });
}

export function testProvider(id: string): Promise<ProviderTestResult> {
  return apiJson<ProviderTestResult>(`/api/v1/providers/${encodeURIComponent(id)}/test`, {
    method: "POST",
  });
}

export interface TaskRouteInfo {
  task_type: string;
  description: string;
  provider_id: string;
  model: string;
  fallback_provider_id: string | null;
  fallback_model: string | null;
  is_custom: boolean;
  calls: number;
  last_used_at: string | null;
}

export interface TaskRoutingResponse {
  active_default: ProvidersResponse["active"];
  routes: TaskRouteInfo[];
}

export function getTaskRouting(): Promise<TaskRoutingResponse> {
  return apiJson<TaskRoutingResponse>("/api/v1/providers/routing", { cache: "no-store" });
}

export function setTaskRoute(
  taskType: string,
  payload: { provider_id: string; model: string }
): Promise<TaskRouteInfo> {
  return apiJson<TaskRouteInfo>(
    `/api/v1/providers/routing/${encodeURIComponent(taskType)}`,
    {
      method: "PUT",
      headers: JSON_HEADERS,
      body: JSON.stringify(payload),
    }
  );
}

export function resetTaskRoute(taskType: string): Promise<{ task_type: string; reset: boolean }> {
  return apiJson<{ task_type: string; reset: boolean }>(
    `/api/v1/providers/routing/${encodeURIComponent(taskType)}`,
    { method: "DELETE" }
  );
}
