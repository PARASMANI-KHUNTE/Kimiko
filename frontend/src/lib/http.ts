export const JSON_HEADERS = { "Content-Type": "application/json" } as const;
export const DEFAULT_TIMEOUT_MS = 15_000;

/** Read a useful error message out of a failed FastAPI/JSON response. */
export async function describeError(resp: Response): Promise<string> {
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
    // Fall through to status line below.
  }
  return `Request failed (${resp.status}${resp.statusText ? ` ${resp.statusText}` : ""})`;
}

/**
 * Fetch with a timeout while composing any caller-provided ``AbortSignal``.
 * If the external signal is already aborted, abort immediately before fetching.
 */
export async function fetchWithTimeout(
  input: RequestInfo | URL,
  init: RequestInit = {},
  timeoutMs = DEFAULT_TIMEOUT_MS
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

/** Perform a JSON fetch with timeout and standardized error extraction. */
export async function apiJson<T>(
  input: RequestInfo | URL,
  init: RequestInit = {},
  timeoutMs = DEFAULT_TIMEOUT_MS
): Promise<T> {
  const resp = await fetchWithTimeout(input, init, timeoutMs);
  if (!resp.ok) throw new Error(await describeError(resp));
  return resp.json() as Promise<T>;
}
