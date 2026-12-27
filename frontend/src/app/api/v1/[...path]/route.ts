import type { NextRequest } from "next/server";
import { forwardToApi } from "@/lib/proxy";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

async function proxy(
  request: NextRequest,
  { params }: { params: Promise<{ path: string[] }> }
): Promise<Response> {
  const { path } = await params;
  if (path.some((segment) => segment === "." || segment === "..")) {
    return Response.json({ detail: "Invalid path segment" }, { status: 400 });
  }
  const encodedPath = path.map((segment) => encodeURIComponent(segment)).join("/");
  const query = request.nextUrl.searchParams.toString();
  const targetPath = `/v1/${encodedPath}${query ? `?${query}` : ""}`;

  return forwardToApi({
    request,
    targetPath,
    requireAuth: true,
    forwardRequestHeaders: true,
  });
}

export const GET = proxy;
export const POST = proxy;
export const PUT = proxy;
export const PATCH = proxy;
export const DELETE = proxy;
