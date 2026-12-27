import { forwardToApi } from "@/lib/proxy";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export function GET(request: Request): Promise<Response> {
  return forwardToApi({
    request,
    targetPath: "/health",
    formatError: (message) =>
      Response.json(
        { status: "offline", detail: `Kimiko API unavailable: ${message}` },
        { status: 502 }
      ),
  });
}
