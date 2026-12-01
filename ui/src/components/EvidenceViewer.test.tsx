import { fireEvent, render, screen } from "@testing-library/react";
import type { ReactNode } from "react";
import { reviewEnvelope } from "@/test/fixtures";
import { BboxOverlay } from "./BboxOverlay";

vi.mock("react-pdf", () => ({
  pdfjs: { GlobalWorkerOptions: {} },
  Document: ({ children }: { children: ReactNode }) => <div data-testid="doc">{children}</div>,
  Page: ({ onLoadSuccess }: { onLoadSuccess?: (p: { originalWidth: number }) => void }) => {
    onLoadSuccess?.({ originalWidth: 612 });
    return <canvas data-testid="canvas" />;
  },
}));
vi.mock("react-pdf/dist/Page/TextLayer.css", () => ({}));

describe("BboxOverlay", () => {
  it("scales the locator bbox (PDF points, top-left) to the rendered page", () => {
    render(
      <BboxOverlay
        scale={2}
        activeId="E-1"
        boxes={[
          { id: "E-1", bbox: [54, 207.2, 484.1, 216.2], label: "line 7", verified: true },
          { id: "E-2", bbox: null, label: "no box", verified: true },
        ]}
      />,
    );
    const box = screen.getByTestId("bbox-E-1");
    expect(box).toHaveStyle({ left: "105px", top: "411.4px" });
    expect(box).toHaveAttribute("aria-pressed", "true");
    expect(screen.queryByTestId("bbox-E-2")).toBeNull();
  });
});

describe("EvidenceViewer", () => {
  it("draws the citations of the page, shows the quote and V1–V5, and steps between citations", async () => {
    const { EvidenceViewer } = await import("./EvidenceViewer");
    const env = reviewEnvelope();
    const onStep = vi.fn();
    const onSelect = vi.fn();
    const active = env.evidence[1]!;
    render(
      <EvidenceViewer file="/x.pdf" page={1} evidence={env.evidence} activeId={active.evidence_id}
        onSelect={onSelect} onStep={onStep} canStep={{ prev: true, next: false }}
        dispute={{ unavailable: "not served" }} width={612} />,
    );
    expect(screen.getByTestId(`bbox-${active.evidence_id}`)).toHaveAttribute("data-active", "true");
    expect(screen.getByText(active.quote)).toBeInTheDocument();
    expect(screen.getByText(/quote found at locator/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Previous citation" }));
    expect(onStep).toHaveBeenCalledWith(-1);
    expect(screen.getByRole("button", { name: "Next citation" })).toBeDisabled();
    fireEvent.click(screen.getByTestId(`bbox-${env.evidence[0]!.evidence_id}`));
    expect(onSelect).toHaveBeenCalledWith(env.evidence[0]!.evidence_id);
    expect(screen.getByText(/Dispute:/)).toHaveTextContent("not served");
  });
});
