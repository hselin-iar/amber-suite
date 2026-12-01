import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { reviewEnvelope } from "@/test/fixtures";
import { countdown, NeedsYouInbox, type InboxItem } from "./NeedsYouInbox";

const env = reviewEnvelope();
const oi = env.open_items[0]!;
const item = (over: Partial<InboxItem> = {}): InboxItem => ({
  open_item_id: oi.open_item_id,
  run_id: "RUN-1",
  reason_code: oi.reason_code,
  owner_role: oi.owner_role,
  blocking: oi.blocking,
  deadline: oi.deadline,
  question: oi.question,
  answer_schema: oi.answer_schema,
  finding_ids: oi.finding_ids,
  state: "open",
  ...over,
});
const NOW = new Date("2026-12-02T09:00:00Z");

describe("NeedsYouInbox", () => {
  it("counts days to the deadline", () => {
    expect(countdown("2026-12-04", NOW)).toEqual({ text: "due in 2 days", late: false });
    expect(countdown("2026-12-01", NOW)).toEqual({ text: "overdue by 1 day", late: true });
    expect(countdown(null, NOW).text).toBe("no deadline");
  });

  it("groups by owner role and sorts by deadline", () => {
    render(
      <NeedsYouInbox now={NOW} onAnswer={vi.fn()} items={[
        item({ open_item_id: "OI-LATE", deadline: "2026-12-09", question: "later" }),
        item({ open_item_id: "OI-SOON", deadline: "2026-12-03", question: "sooner" }),
        item({ open_item_id: "OI-OP", owner_role: "operator", question: "op" }),
      ]} />,
    );
    const est = screen.getByRole("region", { name: /estimator/ });
    const qs = within(est).getAllByText(/sooner|later/).map((n) => n.textContent);
    expect(qs).toEqual(["sooner", "later"]);
    expect(screen.getByRole("region", { name: /operator/ })).toBeInTheDocument();
  });

  it("renders the answer_schema as a form, validates it, and sends the answer", async () => {
    const onAnswer = vi.fn().mockResolvedValue({ state: "applied" });
    render(<NeedsYouInbox now={NOW} items={[item()]} onAnswer={onAnswer} initialOpen={oi.open_item_id} />);
    // required field empty: ajv stops the submit
    fireEvent.click(screen.getByRole("button", { name: "Send answer" }));
    await new Promise((r) => setTimeout(r, 50));
    expect(onAnswer).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText(/Quantity basis/), { target: { value: "2" } });
    fireEvent.click(screen.getByRole("button", { name: "Send answer" }));
    await waitFor(() => expect(onAnswer).toHaveBeenCalledTimes(1));
    expect(onAnswer.mock.calls[0]![1]).toEqual({ quantity_basis: "ask_bidder" });
    expect(await screen.findByText(/Answer sent/)).toBeInTheDocument();
  });

  it("shows a rejection and keeps the form", async () => {
    const onAnswer = vi.fn().mockResolvedValue({ state: "rejected", reason: "needs a named human" });
    render(<NeedsYouInbox now={NOW} items={[item()]} onAnswer={onAnswer} initialOpen={oi.open_item_id} />);
    fireEvent.change(screen.getByLabelText(/Quantity basis/), { target: { value: "0" } });
    fireEvent.click(screen.getByRole("button", { name: "Send answer" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("needs a named human");
  });

  it("explains a schema held by reference, and lists closed items", () => {
    render(<NeedsYouInbox now={NOW} onAnswer={vi.fn()} initialOpen="OI-REF" items={[
      item({ open_item_id: "OI-REF", answer_schema: "schema://x" }),
      item({ open_item_id: "OI-DONE", state: "answered" }),
    ]} />);
    expect(screen.getByText(/held by/)).toBeInTheDocument();
    expect(within(screen.getByTestId("item-OI-DONE")).getByText("answered")).toBeInTheDocument();
  });

  it("teaches when empty", () => {
    render(<NeedsYouInbox items={[]} onAnswer={vi.fn()} />);
    expect(screen.getByText("Nothing needs you.")).toBeInTheDocument();
  });
});

describe("NeedsYouInbox keyboard", () => {
  it("moves between items with the arrow keys", () => {
    render(<NeedsYouInbox now={NOW} onAnswer={vi.fn()} items={[item({ open_item_id: "OI-A" }), item({ open_item_id: "OI-B", deadline: "2026-12-09" })]} />);
    const [a, b] = screen.getAllByRole("button", { expanded: false });
    a!.focus();
    fireEvent.keyDown(a!, { key: "ArrowDown" });
    expect(document.activeElement).toBe(b);
  });
});
