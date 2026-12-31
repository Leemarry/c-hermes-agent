import { NextRequest } from "next/server";
export const runtime = "nodejs";
export const dynamic = "force-dynamic";
const REQ_HEADERS = ["authorization", "content-type", "accept", "x-agent-channel"];
const RES_HEADERS = ["content-type", "content-disposition", "cache-control", "x-accel-buffering"];
function pick(from: Headers, keys: string[]) {
  const h = new Headers();
  keys.forEach((k) => {
    const v = from.get(k);
    if (v) h.set(k, v);
  });
  return h;
}
async function proxyRequest(req: NextRequest, context: { params: Promise<{ path: string[] }> }) {
  const { path } = await context.params;
  const baseUrl = (process.env.INTERNAL_API_BASE_URL || "http://localhost:8100").replace(/\/$/, "");
  const hasBody = req.method !== "GET" && req.method !== "HEAD";
  const upstream = await fetch(`${baseUrl}/api/v1/${path.join("/")}${req.nextUrl.search || ""}`, {
    method: req.method,
    headers: pick(req.headers, REQ_HEADERS),
    body: hasBody ? await req.arrayBuffer() : undefined,
    redirect: "manual",
  });
  return new Response(upstream.body, {
    status: upstream.status,
    statusText: upstream.statusText,
    headers: pick(upstream.headers, RES_HEADERS),
  });
}
export const GET = proxyRequest,
  POST = proxyRequest,
  PUT = proxyRequest,
  PATCH = proxyRequest,
  DELETE = proxyRequest;
