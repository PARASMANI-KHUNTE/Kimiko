import type { NextRequest } from "next/server";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

function getApiOrigin(): string {
  return (process.env.KIMIKO_API_URL || "http://localhost:8000").replace(/\/+$/, "");
}

const STRIPPED_REQUEST_HEADERS = new Set([
  "authorization",
  "host",
  "content-length",
  "connection",
  "accept-encoding",
  "cookie",
  "transfer-encoding",
  "keep-alive",
  "upgrade",
  "te",
  "trailer",
]);

/**
 * Server-side proxy for the Kimiko API.
 *
 * The browser never sees the API key: it is injected here from a private
 * server-only environment variable. Requests targeting /api/v1/* are forwarded
 * to the FastAPI /v1/* routes, including streaming responses.
 */
async function proxy(
  request: NextRequest,
  { params }: { params: Promise<{ path: string[] }> }
): Promise<Response> {
  const apiKey = process.env.KIMIKO_API_KEY;
  if (!apiKey) {
    return Response.json(
      { detail: "KIMIKO_API_KEY is not configured on the web server" },
      { status: 503 }
    );
  }

  const { path } = await params;
  if (path.some((segment) => segment === "." || segment === "..")) {
    return Response.json({ detail: "Invalid path segment" }, { status: 400 });
  }
  const encodedPath = path.map((segment) => encodeURIComponent(segment)).join("/");
  const query = request.nextUrl.searchParams.toString();
  const target = `${getApiOrigin()}/v1/${encodedPath}${query ? `?${query}` : ""}`;

  const connectionTokens = new Set(
    (request.headers.get("connection") || "")
      .split(",")
      .map((s) => s.trim().toLowerCase())
      .filter(Boolean)
  );
  const headers = new Headers();
  for (const [name, value] of request.headers.entries()) {
    const lower = name.toLowerCase();
    if (
      STRIPPED_REQUEST_HEADERS.has(lower) ||
      lower.startsWith("proxy-") ||
      connectionTokens.has(lower)
    ) {
      continue;
    }
    headers.set(name, value);
  }
  headers.set("Authorization", `Bearer ${apiKey}`);

  try {
    const hasBody = request.method !== "GET" && request.method !== "HEAD";
    const fetchInit: RequestInit & { duplex?: "half" } = {
      method: request.method,
      headers,
      body: hasBody ? request.body : undefined,
      signal: request.signal,
      cache: "no-store",
      ...(hasBody && request.body ? { duplex: "half" } : {}),
    };
    const upstream = await fetch(target, fetchInit);

    const responseHeaders = new Headers();
    const contentType = upstream.headers.get("content-type");
    if (contentType) responseHeaders.set("content-type", contentType);
    const contentDisposition = upstream.headers.get("content-disposition");
    if (contentDisposition) responseHeaders.set("content-disposition", contentDisposition);
    const xAccelBuffering = upstream.headers.get("x-accel-buffering");
    if (xAccelBuffering) responseHeaders.set("x-accel-buffering", xAccelBuffering);
    responseHeaders.set("cache-control", "no-store");

    return new Response(upstream.body, {
      status: upstream.status,
      statusText: upstream.statusText,
      headers: responseHeaders,
    });
  } catch (error) {
    const message = error instanceof Error ? error.message : "Unknown upstream error";
    return Response.json({ detail: `Kimiko API unavailable: ${message}` }, { status: 502 });
  }
}

export const GET = proxy;
export const POST = proxy;
export const PUT = proxy;
export const PATCH = proxy;
export const DELETE = proxy;
