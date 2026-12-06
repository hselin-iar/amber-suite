import { demoRequest } from "./demo";

describe("demoRequest", () => {
  it("is the golden demo body with the requested size and no invented ids", () => {
    const r = demoRequest("large");
    expect(r.options).toMatchObject({ size_hint: "large", response_format: "concise" });
    expect(r.document_ids).toEqual(["D-A", "D-B"]);
    expect(r.mode).toBe("OFFLINE_SNAPSHOT");
    expect(demoRequest("medium").options).toMatchObject({ size_hint: "medium" });
  });
});
