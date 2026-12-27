export const runtime = "nodejs";
export const dynamic = "force-dynamic";

function getApiOrigin(): string {
  return (process.env.KIMIKO_API_URL || "http://localhost:8000").replace(/\/+$/, "");
}

export async function GET(request: Request): Promise<Response> {
  const target = `${getApiOrigin()}/metrics`;
  try {
    const upstream = await fetch(target, {
      method: "GET",
      signal: request.signal,
      cache: "no-store",
    });
    const headers = new Headers();
    const contentType = upstream.headers.get("content-type");
    if (contentType) headers.set("content-type", contentType);
    headers.set("cache-control", "no-store");
    return new Response(upstream.body, {
      status: upstream.status,
      statusText: upstream.statusText,
      headers,
    });
  } catch (error) {
    const message = error instanceof Error ? error.message : "Unknown upstream error";
    return new Response(`# Kimiko API unavailable: ${message}\n`, {
      status: 502,
      headers: { "content-type": "text/plain; charset=utf-8", "cache-control": "no-store" },
    });
  }
}
