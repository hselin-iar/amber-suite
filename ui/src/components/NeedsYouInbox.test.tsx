import userEvent from "@testing-library/user-event";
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

describe("NeedsYouInbox empty answers", () => {
  const free = () => item({ open_item_id: "OI-FREE", answer_schema: {}, question: "Which voltage applies?", needed: "the site voltage" });

  it("cannot send nothing or blanks, and states what is needed", async () => {
    const onAnswer = vi.fn().mockResolvedValue({ state: "applied" });
    render(<NeedsYouInbox now={NOW} items={[free()]} onAnswer={onAnswer} initialOpen="OI-FREE" />);
    expect(screen.getByText(/the site voltage/)).toBeInTheDocument();
    const send = screen.getByRole("button", { name: "Send answer" });
    expect(send).toBeDisabled();
    fireEvent.change(screen.getByLabelText(/Your answer/), { target: { value: "   " } });
    expect(send).toBeDisabled();
    fireEvent.submit(send.closest("form")!);
    expect(onAnswer).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText(/Your answer/), { target: { value: " 480 V " } });
    fireEvent.click(send);
    await waitFor(() => expect(onAnswer).toHaveBeenCalledWith(expect.anything(), { answer: "480 V" }));
  });

  const open = (over: Partial<InboxItem>, onUpload = vi.fn(), onAnswer = vi.fn().mockResolvedValue({ state: "applied" })) => {
    render(<NeedsYouInbox now={NOW} items={[item({ open_item_id: "OI-K", ...over })]} onAnswer={onAnswer} onUpload={onUpload} initialOpen="OI-K" />);
    return { onAnswer, onUpload };
  };

  it("offers an upload when a document is asked for, and answers with its id", async () => {
    const onUpload = vi.fn().mockResolvedValue({ document_id: "DOC-1" });
    const { onAnswer } = open({ reason_code: "DOCUMENT_MISSING", answer_schema: { type: "object" }, needed: "Provide the quote document." }, onUpload);
    const input = screen.getByLabelText("File");
    expect(input).toHaveAttribute("type", "file");
    await userEvent.upload(input, new File(["x"], "q.pdf", { type: "application/pdf" }));
    expect(await screen.findByText("Uploaded: q.pdf")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Send answer" }));
    await waitFor(() => expect(onAnswer).toHaveBeenCalledWith(expect.anything(), { document_id: "DOC-1" }));
  });

  it("turns a short field map into a date picker and yes/no choices", async () => {
    const { onAnswer } = open({ answer_schema: { chosen_date: "date", send_request: "boolean" } });
    expect(screen.getByLabelText("Chosen date")).toHaveAttribute("type", "date");
    await userEvent.click(screen.getByRole("radio", { name: "No" }));
    await userEvent.click(screen.getByRole("button", { name: "Send answer" }));
    await waitFor(() => expect(onAnswer).toHaveBeenCalledWith(expect.anything(), { send_request: false }));
  });

  it("gives a confirmation two choices and a note, and a plain question a text box", () => {
    open({ answer_schema: {}, needed: "Confirm each vendor before use." });
    expect(screen.getByRole("radio", { name: "Not confirmed" })).toBeInTheDocument();
    expect(screen.getByLabelText("Note (optional)")).toBeInTheDocument();
  });

  it("asks in words when the schema is an object with no fields", () => {
    render(<NeedsYouInbox now={NOW} items={[item({ open_item_id: "OI-OBJ", answer_schema: { type: "object" } })]} onAnswer={vi.fn()} initialOpen="OI-OBJ" />);
    expect(screen.getByLabelText(/Your answer/)).toBeInTheDocument();
  });

  it("keeps two runs' items with the same id apart", async () => {
    const onAnswer = vi.fn().mockResolvedValue({ state: "applied" });
    const twin = (run_id: string) => item({ run_id, answer_schema: { type: "object" }, question: "What is the site name?", needed: null });
    render(<NeedsYouInbox items={[twin("RUN-1"), twin("RUN-2")]} onAnswer={onAnswer} now={NOW} />);
    const toggles = screen.getAllByRole("button", { expanded: false });
    await userEvent.click(toggles[1]!);
    expect(screen.getAllByLabelText(/Your answer/)).toHaveLength(1);
    await userEvent.type(screen.getByLabelText(/Your answer/), "North yard");
    await userEvent.click(screen.getByRole("button", { name: "Send answer" }));
    expect(onAnswer).toHaveBeenCalledWith(expect.objectContaining({ run_id: "RUN-2" }), { answer: "North yard" });
    expect(toggles[0]).toHaveAttribute("aria-expanded", "false");
  });

  it("does not render an item with neither a finding nor a question", () => {
    render(<NeedsYouInbox now={NOW} onAnswer={vi.fn()} items={[item({ question: null, finding_ids: [] })]} />);
    expect(screen.getByText("Nothing needs you.")).toBeInTheDocument();
  });

  it("submits numeric amount with currency and unit, and rejects invalid ISO currency", async () => {
    const schema = {
      type: "object",
      properties: {
        amount: { type: "number", minimum: 0, title: "Amount" },
        currency: { type: "string", pattern: "^[A-Z]{3}$", title: "Currency (ISO code)" },
        unit: { type: "string", minLength: 1, title: "Unit (optional)" },
      },
      required: ["amount", "currency"],
      additionalProperties: false,
    };
    const { onAnswer } = open({ reason_code: "PLUG_BASIS_NEEDED", answer_schema: schema });
    fireEvent.change(screen.getByLabelText(/Amount/), { target: { value: "1250.5" } });
    fireEvent.change(screen.getByLabelText(/Currency/), { target: { value: "usd" } });
    await userEvent.click(screen.getByRole("button", { name: "Send answer" }));
    await new Promise((r) => setTimeout(r, 50));
    expect(onAnswer).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText(/Currency/), { target: { value: "USD" } });
    fireEvent.change(screen.getByLabelText(/Unit/), { target: { value: "lot" } });
    await userEvent.click(screen.getByRole("button", { name: "Send answer" }));
    await waitFor(() => expect(onAnswer).toHaveBeenCalledWith(expect.anything(), { amount: 1250.5, currency: "USD", unit: "lot" }));
  });

  it("renders pipe-union choices and dates and allows upload retry after failure", async () => {
    const onUpload = vi.fn()
      .mockRejectedValueOnce(new Error("Upload timed out"))
      .mockResolvedValueOnce({ document_id: "DOC-RETRY" });
    const { onAnswer } = open({
      reason_code: "VALUE_CONFLICT",
      answer_schema: { source_of_truth: "schedule|po_log|supplied", date: "date", document_id: "string" },
    }, onUpload);
    expect(screen.getByLabelText(/Date/)).toHaveAttribute("type", "date");
    const fileInput = screen.getByLabelText(/Document/) as HTMLInputElement;
    await userEvent.upload(fileInput, new File(["bad"], "quote.pdf", { type: "application/pdf" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Not uploaded: Upload timed out");
    await userEvent.upload(fileInput, new File(["ok"], "quote.pdf", { type: "application/pdf" }));
    expect(await screen.findByText("Uploaded: quote.pdf")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/Source of truth/), { target: { value: "1" } });
    fireEvent.change(screen.getByLabelText(/Date/), { target: { value: "2026-07-01" } });
    await userEvent.click(screen.getByRole("button", { name: "Send answer" }));
    await waitFor(() => expect(onAnswer).toHaveBeenCalledWith(expect.anything(), {
      source_of_truth: "po_log",
      date: "2026-07-01",
      document_id: "DOC-RETRY",
    }));
  });
});
