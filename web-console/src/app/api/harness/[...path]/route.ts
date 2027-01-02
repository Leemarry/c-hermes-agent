import { NextRequest } from "next/server";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const REQ_HEADERS = ["authorization", "content-type", "accept", "last-event-id", "x-device-token"];
const RES_HEADERS = ["content-type", "cache-control", "x-accel-buffering", "connection"];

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
  const baseUrl = (process.env.INTERNAL_HARNESS_BASE_URL || "http://localhost:8200").replace(/\/$/, "");
  const hasBody = req.method !== "GET" && req.method !== "HEAD";
  const upstream = await fetch(`${baseUrl}/api/harness/${path.join("/")}${req.nextUrl.search || ""}`, {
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

export const GET = proxyRequest;
export const POST = proxyRequest;
export const PUT = proxyRequest;
export const PATCH = proxyRequest;
export const DELETE = proxyRequest;
