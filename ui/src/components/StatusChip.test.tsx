import { render, screen } from "@testing-library/react";
import { StatusChip, statusTone } from "./StatusChip";

describe("StatusChip", () => {
  it("shows a word and an icon, never colour alone", () => {
    const { container } = render(<StatusChip status="needs_human" />);
    expect(screen.getByText("needs you")).toBeInTheDocument();
    expect(container.querySelector("svg")).not.toBeNull();
    expect(container.firstElementChild).toHaveAttribute("data-tone", "warn");
  });
  it("keeps an unknown status readable", () => {
    render(<StatusChip status="something_new" />);
    expect(screen.getByText("something_new")).toBeInTheDocument();
    expect(statusTone("something_new")).toBe("quiet");
  });
  it("hatches stale", () => {
    expect(statusTone("stale")).toBe("stale");
  });
  it("spins its icon only while running", () => {
    const icon = (status: string) => render(<StatusChip status={status} />).container.querySelector("svg")!;
    expect(icon("running")).toHaveClass("animate-spin");
    expect(icon("complete")).not.toHaveClass("animate-spin");
  });
});
