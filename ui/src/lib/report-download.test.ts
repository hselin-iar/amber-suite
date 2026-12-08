import { reviewEnvelope } from "@/test/fixtures";
import { buildReport } from "./report-download";

const PNG_1X1 = Uint8Array.from(atob("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII="), (c) => c.charCodeAt(0));

async function readBlob(blob: Blob): Promise<string> {
  return await new Promise<string>((resolve) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.readAsText(blob);
  });
}

it("exports report structure, authorized images and missing evidence without changing the report", async () => {
  const report = document.createElement("div");
  report.innerHTML = "<h2>Executive summary</h2><table><tbody><tr><td>DOC-SYN p.2</td></tr></tbody></table>";
  const before = report.innerHTML;
  const fetcher = vi.spyOn(globalThis, "fetch").mockImplementation(async (url) =>
    String(url).endsWith("ART-SYN") ? new Response(PNG_1X1, {
      headers: { "content-type": "image/png" },
    }) : new Response(null, { status: 404 }));
  try {
    const exported = await buildReport(report, "Quote review", "Dec 8", [
      { artifact_id: "ART-SYN", document_id: "DOC-SYN", url: "https://ignored.invalid", page: 2 },
      { artifact_id: "ART-MISSING", document_id: "DOC-SYN", url: "/missing", page: 3 },
    ], [{ document_id: "DOC-SYN", title: "Offer.pdf", pages: 3, source: "upload", original: true }]);
    const parsed = new DOMParser().parseFromString(await readBlob(exported), "text/html");
    expect(parsed.querySelector("article table")?.textContent).toBe("Offer.pdf p.2");
    expect(parsed.querySelector("img")?.getAttribute("src")).toMatch(/^data:image\/png;base64,/);
    expect(parsed.querySelector("main")?.textContent).toContain("Evidence crop unavailable.");
    expect(fetcher.mock.calls.map(([url]) => url)).toEqual(["/api/v1/artifacts/ART-SYN", "/api/v1/artifacts/ART-MISSING"]);
    expect(report.innerHTML).toBe(before);
  } finally {
    fetcher.mockRestore();
  }
});

it("strips internal IDs, anchors citation chips beside findings, omits unauthorized docs, and includes checks/open items without mutating envelopes", async () => {
  const env = reviewEnvelope();
  const envSnapshot = JSON.stringify(env);
  const report = document.createElement("div");
  report.innerHTML = [
    '<p>Delivery claim verified <button data-cite-art="ART-123" data-cite-doc="DOC-ALLOW" data-cite-page="2">p.2 crop</button> (F-999).</p>',
    '<p>Uncropped citation <button data-cite-doc="DOC-ALLOW" data-cite-page="5">Spec.pdf · p.5</button>.</p>',
  ].join("");
  const fetcher = vi.spyOn(globalThis, "fetch").mockImplementation(async (url) =>
    String(url).includes("ART-123")
      ? new Response(PNG_1X1, { headers: { "content-type": "image/png" } })
      : new Response(null, { status: 403 }));
  try {
    const exported = await buildReport(
      report,
      "Switchgear review",
      "2026-12-08",
      [
        { artifact_id: "ART-123", document_id: "DOC-ALLOW", url: "/api/v1/artifacts/ART-123", page: 2, caption: "Nameplate reading" },
        { artifact_id: "ART-FOREIGN", document_id: "DOC-OTHER-PROJECT", url: "/api/v1/artifacts/ART-FOREIGN", page: 1, caption: "Secret pricing" },
      ],
      [{ document_id: "DOC-ALLOW", title: "Spec.pdf", doc_type: "spec", pages: 10, source: "upload", original: true }],
      { envelopes: [env], effort: "Thorough", projectId: "PRJ-SYN", runId: env.run.run_id },
    );
    const html = await readBlob(exported);
    const parsed = new DOMParser().parseFromString(html, "text/html");
    const mainText = parsed.querySelector("main")?.textContent ?? "";

    expect(mainText).toContain("Spec.pdf, p.2");
    expect(mainText).not.toContain("F-999");
    expect(mainText).not.toContain("ART-123");
    expect(mainText).toContain("Requirements & Assessment Results");
    expect(mainText).toContain("Outstanding Decisions & Evidence Gaps");
    expect(mainText).toContain("Evidence excerpt unavailable: Spec.pdf, page 5 was cited directly without a cropped region image.");
    expect(mainText).toContain("Evidence crop unavailable (outside authorized scope).");
    expect(mainText).not.toContain("Secret pricing");
    // ART-FOREIGN must never even be requested when its document_id is outside authorized documents.
    expect(fetcher).toHaveBeenCalledTimes(1);
    expect(fetcher.mock.calls[0]![0]).toContain("/api/v1/artifacts/ART-123?");
    // crop anchored immediately after the citing paragraph
    const firstPara = parsed.querySelector("article p");
    expect(firstPara?.nextElementSibling?.tagName).toBe("FIGURE");
    expect(JSON.stringify(env)).toBe(envSnapshot);
  } finally {
    fetcher.mockRestore();
  }
});
