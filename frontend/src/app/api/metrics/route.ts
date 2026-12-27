import { forwardToApi } from "@/lib/proxy";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export function GET(request: Request): Promise<Response> {
  return forwardToApi({
    request,
    targetPath: "/metrics",
    formatError: (message) =>
      new Response(`# Kimiko API unavailable: ${message}\n`, {
        status: 502,
        headers: { "content-type": "text/plain; charset=utf-8", "cache-control": "no-store" },
      }),
  });
}
