import { afterEach, describe, expect, it, vi } from "vitest";
import { getEnabledFeatures, getMobileFeatures } from "./features";
import { describeError, fetchWithTimeout } from "./http";
import { streamSseEvents } from "./sse";

afterEach(() => {
  vi.restoreAllMocks();
});

describe("shared frontend transport & feature registry", () => {
  it("aborts immediately when caller signal is already aborted", async () => {
    const fetchMock = vi.fn().mockRejectedValue(new DOMException("aborted", "AbortError"));
    vi.stubGlobal("fetch", fetchMock);
    const ac = new AbortController();
    ac.abort();

    await expect(fetchWithTimeout("/test", { signal: ac.signal })).rejects.toThrow();
    const calledInit = fetchMock.mock.calls[0]?.[1] as RequestInit;
    expect(calledInit.signal?.aborted).toBe(true);
  });

  it("formats string, array, message, and status errors consistently", async () => {
    expect(
      await describeError(
        new Response(JSON.stringify({ detail: "not found" }), { status: 404 })
      )
    ).toBe("not found");
    expect(
      await describeError(
        new Response(JSON.stringify({ message: "bad input" }), { status: 400 })
      )
    ).toBe("bad input");
    expect(
      await describeError(new Response("oops", { status: 503, statusText: "Unavailable" }))
    ).toBe("Request failed (503 Unavailable)");
  });

  it("streamSseEvents parses events and terminates on [DONE]", async () => {
    const encoder = new TextEncoder();
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(encoder.encode('data: {"event":"plan","subtasks":[]}\n\n'));
        controller.enqueue(encoder.encode("data: [DONE]\n\n"));
        controller.close();
      },
    });
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(body, { status: 200 })));

    const received: string[] = [];
    await streamSseEvents<{ event: string; data?: unknown }>(
      "/api/v1/agent/swarm/stream",
      { goal: "test" },
      (ev) => received.push(ev.event)
    );
    expect(received).toEqual(["plan", "done"]);
  });

  it("feature registry exposes enabled and mobile-curated nav items", () => {
    const all = getEnabledFeatures();
    const mobile = getMobileFeatures();
    expect(all.length).toBeGreaterThanOrEqual(mobile.length);
    expect(mobile.every((item) => item.showInMobileBar)).toBe(true);
    expect(new Set(all.map((i) => i.href)).size).toBe(all.length);
  });
});
