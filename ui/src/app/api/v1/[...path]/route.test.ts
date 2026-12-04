import type { NextRequest } from "next/server";
import { GET } from "./route";

function request(path: string): [NextRequest, { params: Promise<{ path: string[] }> }] {
  const req = {
    method: "GET",
    headers: new Headers({ accept: "application/json" }),
    nextUrl: new URL(`http://127.0.0.1:3000/api/v1/${path}`),
    signal: new AbortController().signal,
  } as unknown as NextRequest;
  return [req, { params: Promise.resolve({ path: path.split("/") }) }];
}

describe("api pass-through upstream allow-list", () => {
  const reply = () => vi.fn().mockResolvedValue(new Response("{}", { status: 200 }));
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

  it("refuses a non-local upstream when no extra hosts are listed", async () => {
    const fetch = reply();
    vi.stubGlobal("fetch", fetch);
    vi.stubEnv("AMBER_API_URL", "http://api:8000");
    vi.stubEnv("AMBER_API_EXTRA_HOSTS", "");
    const res = await GET(...request("health"));
    expect(res.status).toBe(500);
    expect(await res.json()).toMatchObject({ code: "CONFIG" });
    expect(fetch).not.toHaveBeenCalled();
  });

  it("forwards to a host named in AMBER_API_EXTRA_HOSTS (private stack: api)", async () => {
    const fetch = reply();
    vi.stubGlobal("fetch", fetch);
    vi.stubEnv("AMBER_API_URL", "http://api:8000");
    vi.stubEnv("AMBER_API_EXTRA_HOSTS", " other , API ");
    const res = await GET(...request("health"));
    expect(res.status).toBe(200);
    expect(String(fetch.mock.calls[0]![0])).toBe("http://api:8000/v1/health");
  });

  it("still refuses a host that is not listed", async () => {
    const fetch = reply();
    vi.stubGlobal("fetch", fetch);
    vi.stubEnv("AMBER_API_URL", "http://example.com:8000");
    vi.stubEnv("AMBER_API_EXTRA_HOSTS", "api,,");
    const res = await GET(...request("health"));
    expect(res.status).toBe(500);
    expect(fetch).not.toHaveBeenCalled();
  });

  it("ignores extra hosts that are not single-label service names", async () => {
    const fetch = reply();
    vi.stubGlobal("fetch", fetch);
    vi.stubEnv("AMBER_API_EXTRA_HOSTS", "api.example.com, 10.0.0.5 ,[fe80::1],fe80::1");
    for (const url of [
      "http://api.example.com:8000",
      "http://10.0.0.5:8000",
      "http://[fe80::1]:8000",
    ]) {
      vi.stubEnv("AMBER_API_URL", url);
      const res = await GET(...request("health"));
      expect(res.status).toBe(500);
    }
    expect(fetch).not.toHaveBeenCalled();
  });

  it("keeps loopback allowed without any extra hosts", async () => {
    const fetch = reply();
    vi.stubGlobal("fetch", fetch);
    vi.stubEnv("AMBER_API_URL", "http://127.0.0.1:8765");
    const res = await GET(...request("runs/RUN-1"));
    expect(res.status).toBe(200);
    expect(String(fetch.mock.calls[0]![0])).toBe("http://127.0.0.1:8765/v1/runs/RUN-1");
  });
});
