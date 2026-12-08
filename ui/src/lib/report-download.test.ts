import { buildReport } from "./report-download";

it("exports report structure, authorized images and missing evidence without changing the report", async () => {
  const report = document.createElement("div");
  report.innerHTML = "<h2>Executive summary</h2><table><tbody><tr><td>DOC-SYN p.2</td></tr></tbody></table>";
  const before = report.innerHTML;
  const png = Uint8Array.from(atob("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII="), (c) => c.charCodeAt(0));
  const fetcher = vi.spyOn(globalThis, "fetch").mockImplementation(async (url) =>
    String(url).endsWith("ART-SYN") ? new Response(png, {
      headers: { "content-type": "image/png" },
    }) : new Response(null, { status: 404 }));
  try {
    const exported = await buildReport(report, "Quote review", "Dec 8", [
      { artifact_id: "ART-SYN", document_id: "DOC-SYN", url: "https://ignored.invalid", page: 2 },
      { artifact_id: "ART-MISSING", document_id: "DOC-SYN", url: "/missing", page: 3 },
    ], [{ document_id: "DOC-SYN", title: "Offer.pdf", pages: 3, source: "upload", original: true }]);
    const text = await new Promise<string>((resolve) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result));
      reader.readAsText(exported);
    });
    const parsed = new DOMParser().parseFromString(text, "text/html");
    expect(parsed.querySelector("table")?.textContent).toBe("Offer.pdf p.2");
    expect(parsed.querySelector("img")?.getAttribute("src")).toMatch(/^data:image\/png;base64,/);
    expect(parsed.querySelector("main")?.textContent).toContain("Evidence crop unavailable.");
    expect(fetcher.mock.calls.map(([url]) => url)).toEqual(["/api/v1/artifacts/ART-SYN", "/api/v1/artifacts/ART-MISSING"]);
    expect(report.innerHTML).toBe(before);
  } finally {
    fetcher.mockRestore();
  }
});
