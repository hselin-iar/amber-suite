import type { Envelope } from "@/contract";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { streamChat, type ChatStreamHandlers } from "@/lib/api";
import { useThreads } from "@/lib/threads";
import AskPage from "./page";

const nav = vi.hoisted(() => ({ t: null as string | null }));
vi.mock("next/navigation", () => ({
  useSearchParams: () => ({ get: (k: string) => (k === "t" ? nav.t : null) }),
  useRouter: () => ({ push: (url: string) => { nav.t = url.split("t=")[1] ?? null; } }),
}));
vi.mock("@tanstack/react-query", async (original) => ({
  ...(await original<typeof import("@tanstack/react-query")>()),
  useQueryClient: () => ({ invalidateQueries: vi.fn() }),
}));
vi.mock("@/lib/api", async (original) => ({
  ...(await original<typeof import("@/lib/api")>()),
  getJson: vi.fn().mockResolvedValue({ runs: [] }),
  streamChat: vi.fn(),
  uploadDocument: vi.fn(async (f: File) => {
    if (f.name === "bad.pdf") throw new Error("Internal Server Error");
    return { document_id: "DOC-GOOD", title: f.name, pages: 1, source: "upload", original: true };
  }),
  useServedRoutes: () => ({ data: { routes: [{ kind: "suite", path: "/suite/assess_package", specialist: null, name: "suite.assess_package", summary: null }, { kind: "specialist", path: "/lead_time/assess", specialist: "lead_time", name: "lead_time.assess", summary: null }] } }),
  useDocuments: () => ({ data: { documents: [] } }),
  useProfile: () => ({ data: { id: "cloud" } }),
  useRunIndex: () => ({}),
  useRunIndexWatch: () => ({}),
  useServerRunStates: () => [],
}));

// the questions panel has its own tests: here it only hands an answer to the page
vi.mock("./_ask/TurnAsks", async () => {
  const { continueWith } = await import("@/lib/answers");
  const { reviewEnvelope } = await import("@/test/fixtures");
  const question = "No document gives a lead time. Can you get one? Documents state: 42 weeks.";
  return {
    TurnAsks: ({ runIds, onContinued }: {
      runIds: string[];
      onContinued: (result: Envelope, findings: Set<string>, items: Set<string>) => void;
    }) =>
      runIds.length > 0 && (
        <>
        <button
          type="button"
          onClick={() => continueWith({ run_id: runIds[0]!, reason_code: "EVIDENCE_INSUFFICIENT", from_role: "lead_time", question }, { note: "use 42 weeks" })}
        >
          answer the question
        </button>
        <button type="button" onClick={() => {
          const base = reviewEnvelope();
          const evidence = { ...base.evidence[0]!, evidence_id: "EV-QUOTE", document_id: "DOC-SYNQUOTE", locator: { page: 2, bbox: null }, verified: true };
          const finding = { ...base.findings[0]!, finding_id: "F-QUOTE", statement: "The quote states 12 weeks.", evidence_ids: [evidence.evidence_id] };
          onContinued({ ...base, result_id: "RES-CONTINUED", findings: [finding], evidence: [evidence], open_items: [] }, new Set(), new Set());
        }}>finish handoff</button>
        </>
      ),
  };
});

describe("Ask page", () => {
  beforeEach(() => {
    nav.t = null;
    useThreads.setState({ threads: [], answers: [] });
  });

  it("marks a stream that ends without chat.done as failed and keeps the partial text", async () => {
    vi.mocked(streamChat).mockImplementation(async (_req, h: ChatStreamHandlers) => h.onDelta?.("half an ans"));
    render(<AskPage />);
    await userEvent.type(screen.getByRole("textbox", { name: "Ask the specialists" }), "check this{Enter}");
    await waitFor(() => expect(useThreads.getState().threads[0]?.state).toBe("failed"));
    expect(useThreads.getState().threads[0]?.replyText).toBe("half an ans");
  });

  it("adds cited handoff results to the original answer exactly once", async () => {
    vi.mocked(streamChat).mockImplementation(async (_req, h) => {
      h.onRun?.({ run_id: "RUN-ORIGINAL" });
      h.onDelta?.("Original reply.");
      h.onDone?.({ status: "ok" });
    });
    render(<AskPage />);
    await userEvent.type(screen.getByRole("textbox", { name: "Ask the specialists" }), "check this{Enter}");
    const finish = await screen.findByRole("button", { name: "finish handoff" });
    await userEvent.click(finish);
    await userEvent.click(finish);
    expect(useThreads.getState().threads).toHaveLength(1);
    const reply = useThreads.getState().threads[0]?.replyText ?? "";
    expect(reply).toContain("Original reply.");
    expect(reply).toContain("The quote states 12 weeks. [[DOC-SYNQUOTE, p.2]] (F-QUOTE)");
    expect(reply.match(/F-QUOTE/g)).toHaveLength(1);
  });

  it("reports a failed file by name and still uploads the others", async () => {
    render(<AskPage />);
    await userEvent.upload(screen.getByLabelText("Upload file input"), [
      new File(["x"], "bad.pdf", { type: "application/pdf" }),
      new File(["x"], "good.pdf", { type: "application/pdf" }),
    ]);
    expect(await screen.findByText(/bad\.pdf: Internal Server Error/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Detach DOC-GOOD" })).toBeInTheDocument();
  });

  it("keeps a follow-up in the same chat and sends what is above it", async () => {
    const asked: Parameters<typeof streamChat>[0][] = [];
    vi.mocked(streamChat).mockImplementation(async (req, h: ChatStreamHandlers) => {
      asked.push(req);
      h.onDelta?.(`answer ${asked.length}`);
      h.onDone?.({ status: "ok" });
    });
    render(<AskPage />);
    await userEvent.upload(screen.getByLabelText("Upload file input"), new File(["x"], "good.pdf", { type: "application/pdf" }));
    await userEvent.type(screen.getByRole("textbox", { name: "Ask the specialists" }), "check this{Enter}");
    await waitFor(() => expect(useThreads.getState().threads[0]?.state).toBe("answered"));
    await userEvent.type(screen.getByRole("textbox", { name: "Ask the specialists" }), "and why{Enter}");
    await waitFor(() => expect(asked).toHaveLength(2));

    const [follow, first] = useThreads.getState().threads;
    expect(follow!.chatId).toBe(first!.id);
    expect(nav.t).toBe(first!.id);
    expect(asked[1]).toMatchObject({
      prompt: "and why",
      document_ids: ["DOC-GOOD"],
      reviewed_document_ids: ["DOC-GOOD"],
      history: [{ role: "user", content: "check this" }, { role: "assistant", content: "answer 1" }],
    });
    expect(screen.getAllByRole("article", { name: "Your request" })).toHaveLength(2);
  });

  it("stops on the stop button and puts the request back in the box", async () => {
    let signal: AbortSignal | undefined;
    vi.mocked(streamChat).mockImplementation(
      (_req, _h, s) =>
        new Promise((_resolve, reject) => {
          signal = s;
          s?.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")));
        }),
    );
    render(<AskPage />);
    const box = () => screen.getByRole("textbox", { name: "Ask the specialists" });
    await userEvent.type(box(), "check this{Enter}");
    await userEvent.click(await screen.findByRole("button", { name: "Stop" }));
    expect(signal?.aborted).toBe(true);
    expect(useThreads.getState().threads).toHaveLength(0);
    expect(box()).toHaveValue("check this");
    expect(screen.getByRole("button", { name: "Send" })).toBeInTheDocument();
  });

  it("carries on with an answered question, after the turn being written ends", async () => {
    const asked: Parameters<typeof streamChat>[0][] = [];
    let finish = () => {};
    vi.mocked(streamChat).mockImplementation(async (req, h: ChatStreamHandlers) => {
      asked.push(req);
      if (asked.length === 1) h.onRun?.({ run_id: "RUN-1" });
      h.onDelta?.(`answer ${asked.length}`);
      if (asked.length === 1) await new Promise<void>((resolve) => { finish = resolve; });
      h.onDone?.({ status: "ok" });
    });
    render(<AskPage />);
    await userEvent.upload(screen.getByLabelText("Upload file input"), new File(["x"], "good.pdf", { type: "application/pdf" }));
    await userEvent.type(screen.getByRole("textbox", { name: "Ask the specialists" }), "check this{Enter}");
    await userEvent.type(screen.getByRole("textbox", { name: "Ask the specialists" }), "half a thought");
    await userEvent.click(await screen.findByRole("button", { name: "answer the question" }));
    expect(asked).toHaveLength(1);
    finish();
    await waitFor(() => expect(asked).toHaveLength(2));

    expect(asked[1]).toMatchObject({
      prompt: 'My answer to "No document gives a lead time. Can you get one?": use 42 weeks',
      document_ids: ["DOC-GOOD"],
      reviewed_document_ids: ["DOC-GOOD"],
      specialist: "lead_time",
      history: [{ role: "user", content: "check this" }, { role: "assistant", content: "answer 1" }],
    });
    // what was being typed stays in the box
    expect(screen.getByRole("textbox", { name: "Ask the specialists" })).toHaveValue("half a thought");
  });
});
