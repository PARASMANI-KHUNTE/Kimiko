import { JSON_HEADERS, apiJson } from "./http";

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

export function listMCPServers(): Promise<{ servers: MCPServerInfo[] }> {
  return apiJson<{ servers: MCPServerInfo[] }>("/api/v1/mcp", { cache: "no-store" });
}

export function upsertMCPServer(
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
  return apiJson<MCPServerInfo>(`/api/v1/mcp/${encodeURIComponent(id)}`, {
    method: "PUT",
    headers: JSON_HEADERS,
    body: JSON.stringify(payload),
  });
}

export function toggleMCPServer(id: string, enabled?: boolean): Promise<MCPServerInfo> {
  return apiJson<MCPServerInfo>(`/api/v1/mcp/${encodeURIComponent(id)}/toggle`, {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify({ enabled: enabled ?? null }),
  });
}

export function deleteMCPServer(id: string): Promise<{ deleted: string }> {
  return apiJson<{ deleted: string }>(`/api/v1/mcp/${encodeURIComponent(id)}`, {
    method: "DELETE",
  });
}

export function testMCPServer(id: string): Promise<MCPTestResult> {
  return apiJson<MCPTestResult>(`/api/v1/mcp/${encodeURIComponent(id)}/test`, {
    method: "POST",
  });
}
