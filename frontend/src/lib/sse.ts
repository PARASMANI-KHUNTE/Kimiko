import { describeError } from "./http";

const JSON_HEADERS = { "Content-Type": "application/json" };

/** Incrementally yield non-empty ``data:`` payload blocks from an SSE Response. */
export async function* readSsePayloads(resp: Response): AsyncGenerator<string> {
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

/**
 * Shared SSE POST consumer for structured ``{ event: string, ... }`` streams.
 * Throws if the server returns an ``error`` event or closes before ``done`` / ``[DONE]``.
 */
export async function streamSseEvents<T extends { event: string; data?: unknown }>(
  url: string,
  body: Record<string, unknown>,
  onEvent: (event: T) => void,
  signal?: AbortSignal,
  label = "Stream"
): Promise<void> {
  const resp = await fetch(url, {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify(body),
    signal,
  });
  if (!resp.ok) throw new Error(await describeError(resp));

  let sawDone = false;
  for await (const payload of readSsePayloads(resp)) {
    if (payload === "[DONE]") {
      sawDone = true;
      onEvent({ event: "done" } as T);
      return;
    }
    let obj: T;
    try {
      obj = JSON.parse(payload) as T;
    } catch {
      continue;
    }
    if (obj?.event === "error") {
      throw new Error(typeof obj.data === "string" ? obj.data : `${label} error`);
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
    throw new Error(`${label} ended unexpectedly before completion.`);
  }
}
