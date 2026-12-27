import { afterEach, describe, expect, it, vi } from "vitest";
import { getMetrics, sendChat, streamAgent, streamChat } from "./api";

function sseResponse(chunks: string[]): Response {
  const encoder = new TextEncoder();
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) {
        controller.enqueue(encoder.encode(chunk));
      }
      controller.close();
    },
  });
  return new Response(stream, {
    status: 200,
    headers: { "Content-Type": "text/event-stream" },
  });
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("api client", () => {
  it("streams tokens from Kimiko SSE frames and terminates on done", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        sseResponse([
          'data: {"event":"token","data":"Hello "}\n\n',
          'data: {"event":"token","data":"Kimiko"}\r\n\r\n',
          'data: {"event":"done"}\n\n',
        ])
      )
    );

    const tokens: string[] = [];
    for await (const tok of streamChat("hi")) {
      tokens.push(tok);
    }
    expect(tokens).toEqual(["Hello ", "Kimiko"]);
  });

  it("throws when streamChat ends without a done frame", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        sseResponse(['data: {"event":"token","data":"partial"}\n\n'])
      )
    );

    await expect(async () => {
      const gen = streamChat("hi");
      while (!(await gen.next()).done) {
        // consume stream
      }
    }).rejects.toThrow(/unexpectedly/i);
  });

  it("surfaces error frames from streamAgent", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        sseResponse(['data: {"event":"error","data":"tool crashed"}\n\n'])
      )
    );

    await expect(streamAgent("do thing", 3, () => {})).rejects.toThrow("tool crashed");
  });

  it("formats FastAPI string and array validation errors", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            detail: [{ loc: ["body", "message"], msg: "field required" }],
          }),
          { status: 422, headers: { "Content-Type": "application/json" } }
        )
      )
    );

    await expect(sendChat("")).rejects.toThrow("body.message: field required");
  });

  it("sums labeled Prometheus counters and throws on non-OK metrics response", async () => {
    const sample = [
      "# HELP kimiko_http_requests_total Total requests",
      'kimiko_http_requests_total{method="GET"} 4',
      'kimiko_http_requests_total{method="POST"} 6',
      "kimiko_gpu_temperature_celsius 62",
    ].join("\n");

    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(new Response(sample, { status: 200 }))
      .mockResolvedValueOnce(new Response("boom", { status: 502, statusText: "Bad Gateway" }));
    vi.stubGlobal("fetch", fetchMock);

    const metrics = await getMetrics();
    expect(metrics["kimiko_http_requests_total"]).toBe(10);
    expect(metrics["kimiko_gpu_temperature_celsius"]).toBe(62);

    await expect(getMetrics()).rejects.toThrow(/502/);
  });
});
