import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MarkdownMessage } from "./MarkdownMessage";

describe("MarkdownMessage", () => {
  it("renders headings, lists, bold text, and GFM tables without stray markdown syntax", () => {
    const md = [
      "### Assessment Summary",
      "",
      "The unit is **non-compliant**.",
      "",
      "| Attribute | Spec | Plate |",
      "| :--- | :--- | :--- |",
      "| **Capacity** | 500 kVA | 62,200 kVA |",
      "",
      "* Verify site generator nameplate",
      "* Confirm 50 Hz vs 60 Hz requirement",
    ].join("\n");

    const { container } = render(<MarkdownMessage text={md} />);
    expect(screen.getByText("Assessment Summary")).toBeInTheDocument();
    expect(screen.getByText("non-compliant")).toHaveStyle({ fontWeight: "" });
    expect(screen.getByRole("table")).toBeInTheDocument();
    expect(screen.getByText("62,200 kVA")).toBeInTheDocument();
    expect(screen.getByText("Verify site generator nameplate")).toBeInTheDocument();
    expect(container.textContent).not.toContain("**");
    expect(container.textContent).not.toContain("| :---");
  });

  it.each(["###", "#2 diesel fuel", "##### too deep", "Intro\n#hashtag\nafter"])(
    "terminates on a '#' line that is not a heading: %j",
    (md) => {
      const { container } = render(<MarkdownMessage text={md} streaming />);
      expect(container.textContent).toContain(md.split("\n")[0]);
    },
    5000,
  );

  it("shows a hover popup with the cropped PNG artifact on inline citation hover", async () => {
    const user = userEvent.setup();
    render(
      <MarkdownMessage
        text="Nameplate voltage reads **14,400 V** [[ART-TESTCROP1]]."
        artifacts={[
          {
            artifact_id: "ART-TESTCROP1",
            url: "/api/v1/artifacts/ART-TESTCROP1",
            document_id: "DOC-PLATE-1",
            page: 1,
            caption: "Westinghouse Voltage Stamp",
          },
        ]}
      />,
    );

    const trigger = screen.getByRole("button", { name: /p\.1 crop/i });
    await user.hover(trigger);

    const img = await screen.findByAltText("Westinghouse Voltage Stamp");
    expect(img).toHaveAttribute("src", "/api/v1/artifacts/ART-TESTCROP1");
    expect(await screen.findByText("DOC-PLATE-1")).toBeInTheDocument();
  });

  it("keeps every id of a grouped citation", () => {
    render(<MarkdownMessage text="See [[ART-AAAAAAAAAA1, ART-BBBBBBBBBB2]] and [[DOC-SPEC-1, p.3]]." />);
    expect(screen.getAllByRole("button").map((b) => b.textContent)).toEqual(["ART-AAAAAAAAAA1", "ART-BBBBBBBBBB2", "DOC-SPEC-1 · p.3"]);
  });

  it("shows where a model-written link goes", () => {
    render(<MarkdownMessage text="[OSHA rule](https://example.test/a)" />);
    expect(screen.getByRole("link")).toHaveTextContent("OSHA rule(example.test)");
  });
});
