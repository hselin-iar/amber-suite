/**
 * Same-origin pass-through to the Amber HTTP API on the local host (no logic here).
 *
 * The browser never sees the API key and never talks to another host: it calls `/api/v1/*` on the
 * console's own origin, and this handler forwards the method, query, body, `Last-Event-ID` and
 * content type to `AMBER_API_URL` (default http://127.0.0.1:8765) with `AMBER_API_KEY` attached,
 * then streams the response back unchanged (SSE included). A non-local `AMBER_API_URL` is refused,
 * so the console stays inside the deployment's network boundary; `AMBER_API_EXTRA_HOSTS`
 * (comma-separated) adds single-label service names to that list (entries with `.` or `:` are
 * ignored), which the private stack uses for its `api` service.
 */
import type { NextRequest } from "next/server";

export const dynamic = "force-dynamic";

const LOCAL_HOSTS = new Set(["127.0.0.1", "localhost", "::1", "[::1]"]);

function upstream(): URL {
  const url = new URL(process.env.AMBER_API_URL ?? "http://127.0.0.1:8765");
  const extra = (process.env.AMBER_API_EXTRA_HOSTS ?? "")
    .split(",")
    .map((h) => h.trim().toLowerCase())
    .filter((h) => h !== "" && !h.includes(".") && !h.includes(":")); // service names only
  if (!LOCAL_HOSTS.has(url.hostname) && !extra.includes(url.hostname)) {
    throw new Error(`AMBER_API_URL must be a local host, not ${url.hostname}`);
  }
  return url;
}

const FORWARDED = ["accept", "content-type", "last-event-id"];

async function forward(req: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  const { path } = await ctx.params;
  let base: URL;
  try {
    base = upstream();
  } catch (err) {
    return Response.json({ code: "CONFIG", message: String(err) }, { status: 500 });
  }
  const target = new URL(`/v1/${path.map(encodeURIComponent).join("/")}`, base);
  target.search = req.nextUrl.search;
  const headers = new Headers();
  for (const name of FORWARDED) {
    const v = req.headers.get(name);
    if (v !== null) headers.set(name, v);
  }
  const key = process.env.AMBER_API_KEY;
  if (key) headers.set("x-api-key", key);
  const hasBody = req.method !== "GET" && req.method !== "HEAD";
  let res: Response;
  try {
    res = await fetch(target, {
      method: req.method,
      headers,
      body: hasBody ? await req.arrayBuffer() : undefined,
      signal: req.signal,
      cache: "no-store",
    });
  } catch {
    return Response.json(
      { code: "API_UNREACHABLE", message: `the Amber API at ${base.origin} is not reachable` },
      { status: 502 },
    );
  }
  const out = new Headers();
  for (const name of ["content-type", "cache-control", "content-disposition"]) {
    const v = res.headers.get(name);
    if (v !== null) out.set(name, v);
  }
  if (out.get("content-type")?.startsWith("text/event-stream")) {
    out.set("cache-control", "no-cache, no-transform");
    out.set("x-accel-buffering", "no");
  }
  return new Response(res.body, { status: res.status, headers: out });
}

export const GET = forward;
export const POST = forward;
