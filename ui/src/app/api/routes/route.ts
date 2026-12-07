/**
 * The plan and tool routes the Amber API publishes (read from its own OpenAPI document), so the
 * console offers only what this API actually serves. Server side, same local-host rule as the
 * `/api/v1/*` pass-through; the browser never reads the API's document directly.
 */
import { upstream } from "@/lib/upstream";
import { servedRoutesOf } from "@/lib/served-routes";

export const dynamic = "force-dynamic";

export async function GET() {
  let base: URL;
  try {
    base = upstream();
  } catch (err) {
    return Response.json({ code: "CONFIG", message: String(err) }, { status: 500 });
  }
  const key = process.env.AMBER_API_KEY;
  try {
    const res = await fetch(new URL("/openapi.json", base), {
      headers: key ? { "x-api-key": key, accept: "application/json" } : { accept: "application/json" },
      cache: "no-store",
    });
    if (!res.ok) {
      return Response.json({ code: `HTTP_${res.status}`, message: "the API published no route table" }, { status: 502 });
    }
    return Response.json({ routes: servedRoutesOf(await res.json()) });
  } catch {
    return Response.json(
      { code: "API_UNREACHABLE", message: `the Amber API at ${base.origin} is not reachable` },
      { status: 502 },
    );
  }
}
