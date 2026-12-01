import { ApiError, getJson, postControl, RouteNotServed } from "./api";

describe("api", () => {
  afterEach(() => vi.unstubAllGlobals());
  const reply = (status: number, body: unknown) =>
    vi.fn().mockResolvedValue(new Response(JSON.stringify(body), { status }));

  it("tells a route the API does not serve from a missing record", async () => {
    vi.stubGlobal("fetch", reply(404, { detail: "Not Found" }));
    await expect(getJson("/packages/P/readiness")).rejects.toBeInstanceOf(RouteNotServed);
    vi.stubGlobal("fetch", reply(404, { code: "NOT_FOUND", message: "no result", field: null, retryable: false }));
    const err = await getJson("/results/R").catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err).not.toBeInstanceOf(RouteNotServed);
    expect((err as ApiError).code).toBe("NOT_FOUND");
  });

  it("posts a control with a fresh command id to this origin only", async () => {
    const fetch = reply(200, { command_id: "x", command: "pause_run", state: "applied", reason: null, detail: {} });
    vi.stubGlobal("fetch", fetch);
    await postControl({ command: "pause_run", run_id: "RUN-1" });
    const [url, init] = fetch.mock.calls[0]!;
    expect(url).toBe("/api/v1/controls");
    const body = JSON.parse(String((init as RequestInit).body));
    expect(body).toMatchObject({ command: "pause_run", run_id: "RUN-1", args: {} });
    expect(body.command_id).toMatch(/^CMD-/);
  });
});
