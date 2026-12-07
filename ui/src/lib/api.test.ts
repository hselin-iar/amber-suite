import { ApiError, getJson, postControl, postTool, RouteNotServed, uploadDocument } from "./api";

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

  it("reports a plain-text upload failure with its status, not a JSON syntax error", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("Internal Server Error", { status: 500 })));
    const err = await uploadDocument(new File(["x"], "a.pdf")).catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err).toMatchObject({ code: "HTTP_500", message: "Internal Server Error" });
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

  it("posts a tool request to its generated route with fresh request and correlation ids", async () => {
    const fetch = reply(200, { result_id: "R-1" });
    vi.stubGlobal("fetch", fetch);
    await postTool("private_deployment", "audit_run", {
      schema_version: "1.0.0",
      project_id: "P-SYN-DC1",
      package_id: null,
      jurisdiction_profile_id: "private_us_conservative",
      deployment_profile_id: "private",
      task: { run_ref: { correlation_id: "COR-SYN-DC1-RUN-7" } },
    });
    const [url, init] = fetch.mock.calls[0]!;
    expect(url).toBe("/api/v1/private_deployment/audit_run");
    const body = JSON.parse(String((init as RequestInit).body));
    expect(body).toMatchObject({ project_id: "P-SYN-DC1", caller: "console", task: { run_ref: { correlation_id: "COR-SYN-DC1-RUN-7" } } });
    expect(body.request_id).toMatch(/^REQ-/);
    expect(body.correlation_id).toMatch(/^COR-/);
  });
});
