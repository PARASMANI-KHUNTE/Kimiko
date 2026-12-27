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

/** Resolve the backend API origin at runtime (never baked in at build time). */
export function getApiOrigin(): string {
  return (process.env.KIMIKO_API_URL || "http://localhost:8000").replace(/\/+$/, "");
}

function buildUpstreamHeaders(request: Request, apiKey?: string): Headers {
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
  if (apiKey) {
    headers.set("Authorization", `Bearer ${apiKey}`);
  }
  return headers;
}

export interface ForwardOptions {
  request: Request;
  targetPath: string;
  requireAuth?: boolean;
  forwardRequestHeaders?: boolean;
  formatError?: (message: string) => Response;
}

/** Shared server-side proxy helper for Next.js App Router API routes. */
export async function forwardToApi({
  request,
  targetPath,
  requireAuth = false,
  forwardRequestHeaders = false,
  formatError,
}: ForwardOptions): Promise<Response> {
  let apiKey: string | undefined;
  if (requireAuth) {
    apiKey = process.env.KIMIKO_API_KEY;
    if (!apiKey) {
      return Response.json(
        { detail: "KIMIKO_API_KEY is not configured on the web server" },
        { status: 503 }
      );
    }
  }

  const target = `${getApiOrigin()}${targetPath}`;
  const hasBody = request.method !== "GET" && request.method !== "HEAD";
  const headers = forwardRequestHeaders
    ? buildUpstreamHeaders(request, apiKey)
    : apiKey
    ? new Headers({ Authorization: `Bearer ${apiKey}` })
    : undefined;

  try {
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
    for (const key of ["content-type", "content-disposition", "x-accel-buffering"]) {
      const value = upstream.headers.get(key);
      if (value) responseHeaders.set(key, value);
    }
    responseHeaders.set("cache-control", "no-store");

    return new Response(upstream.body, {
      status: upstream.status,
      statusText: upstream.statusText,
      headers: responseHeaders,
    });
  } catch (error) {
    const message = error instanceof Error ? error.message : "Unknown upstream error";
    if (formatError) return formatError(message);
    return Response.json({ detail: `Kimiko API unavailable: ${message}` }, { status: 502 });
  }
}
