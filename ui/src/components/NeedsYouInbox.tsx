"use client";
/**
 * "Needs you": open items grouped by owner role and sorted by deadline, each answerable inline
 * through a form generated from its `answer_schema` (@rjsf/core, validated with ajv before it is
 * sent), with the inputs `lib/answer-form` picks for what is asked. Submitting hands the answer to `onAnswer`, which posts the `answer_open_item` control;
 * the coordinator writes the HumanDecision. The inbox never records anything itself.
 */
import Form from "@rjsf/core";
import validator from "@rjsf/validator-ajv8";
import { ChevronDown, ChevronRight, Clock, Lock } from "lucide-react";
import { useState } from "react";
import { answerForm } from "@/lib/answer-form";
import { DocumentWidget, type UploadFile } from "./DocumentWidget";
import { StatusChip } from "./StatusChip";

export interface InboxItem {
  open_item_id: string;
  run_id: string;
  reason_code: string;
  owner_role: string;
  from_role?: string | null;
  specialist?: string | null;
  blocking: boolean;
  deadline: string | null;
  question?: string | null;
  needed?: string | null;
  answer_schema: Record<string, unknown> | string | null;
  finding_ids: string[];
  state: "open" | "answered" | "expired";
}

export interface AnswerOutcome {
  state: "applied" | "rejected";
  reason?: string | null;
  detail?: Record<string, unknown>;
}

export interface NeedsYouInboxProps {
  items: InboxItem[];
  onAnswer: (item: InboxItem, answer: Record<string, unknown>) => Promise<AnswerOutcome>;
  /** How a file field uploads; without it the field takes a document id. */
  onUpload?: UploadFile;
  /** Link to the run or finding behind an item. */
  itemLink?: (item: InboxItem) => React.ReactNode;
  now?: Date;
  /** The answer is sent on as the next message of a conversation. */
  continues?: boolean;
  /** Expand this item on mount (deep link `?item=`). */
  initialOpen?: string | null;
}

const DAY = 86_400_000;

/** Two runs can raise the same open item id, so a card is one item in one run. */
const cardKey = (item: Pick<InboxItem, "run_id" | "open_item_id">) => `${item.run_id}:${item.open_item_id}`;

/** "due in 2 days" / "overdue by 1 day" / "no deadline" (calendar days, UTC). */
export function countdown(deadline: string | null, now: Date): { text: string; late: boolean } {
  if (!deadline) return { text: "no deadline", late: false };
  const due = Date.parse(deadline.length === 10 ? `${deadline}T00:00:00Z` : deadline);
  const today = Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate());
  const days = Math.round((due - today) / DAY);
  if (days === 0) return { text: "due today", late: false };
  if (days > 0) return { text: `due in ${days} day${days === 1 ? "" : "s"}`, late: false };
  return { text: `overdue by ${-days} day${days === -1 ? "" : "s"}`, late: true };
}

/** An item with neither a finding nor a question asks for nothing, so it is not shown. */
export function asksSomething(item: Pick<InboxItem, "finding_ids" | "question">): boolean {
  return item.finding_ids.length > 0 || Boolean(item.question?.trim());
}

/** Strings trimmed, all the way down. */
function trimmed(v: unknown): unknown {
  if (typeof v === "string") return v.trim();
  if (Array.isArray(v)) return v.map(trimmed);
  if (v && typeof v === "object") return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, trimmed(x)]));
  return v;
}

/** Nothing to record: missing, blank, or a list or object holding only such values. */
function isEmptyAnswer(v: unknown): boolean {
  if (v === undefined || v === null) return true;
  if (typeof v === "string") return v.trim() === "";
  if (typeof v === "object") return Object.values(v).every(isEmptyAnswer);
  return false;
}

function byImpact(a: InboxItem, b: InboxItem): number {
  if (a.blocking !== b.blocking) return Number(b.blocking) - Number(a.blocking);
  if (a.deadline === b.deadline) return 0;
  if (a.deadline === null) return 1;
  if (b.deadline === null) return -1;
  return a.deadline < b.deadline ? -1 : 1;
}

export function NeedsYouInbox({ items: all, onAnswer, onUpload, itemLink, now, initialOpen, continues }: NeedsYouInboxProps) {
  const [openKey, setOpenKey] = useState<string | null>(() => {
    const linked = all.find((i) => i.open_item_id === initialOpen);
    return linked ? cardKey(linked) : null;
  });
  const [busy, setBusy] = useState<string | null>(null);
  const [outcome, setOutcome] = useState<Record<string, AnswerOutcome>>({});
  const [drafts, setDrafts] = useState<Record<string, unknown>>({});
  const clock = now ?? new Date();
  const items = all.filter(asksSomething);

  const open = items.filter((i) => i.state === "open");
  const closed = items.filter((i) => i.state !== "open");
  const groups = new Map<string, InboxItem[]>();
  for (const item of [...open].sort(byImpact)) {
    const list = groups.get(item.owner_role) ?? [];
    list.push(item);
    groups.set(item.owner_role, list);
  }

  if (items.length === 0) {
    return (
      <div className="empty">
        <strong>Nothing needs you.</strong>
        Open items land here when a specialist cannot finish without a person: a missing quantity
        basis, a policy gate, an expert estimate.
      </div>
    );
  }

  const submit = async (item: InboxItem, raw: unknown) => {
    const data = trimmed(raw) as Record<string, unknown>;
    if (isEmptyAnswer(data)) return;
    setBusy(cardKey(item));
    try {
      const res = await onAnswer(item, data);
      setOutcome((o) => ({ ...o, [cardKey(item)]: res }));
    } catch (err) {
      setOutcome((o) => ({
        ...o,
        [cardKey(item)]: { state: "rejected", reason: err instanceof Error ? err.message : String(err) },
      }));
    } finally {
      setBusy(null);
    }
  };

  // Keyboard: ArrowDown/ArrowUp (or j/k) move between items; Enter/Space opens the answer form.
  const onKeyDown = (ev: React.KeyboardEvent<HTMLDivElement>) => {
    const step = { ArrowDown: 1, j: 1, ArrowUp: -1, k: -1 }[ev.key];
    const target = ev.target as HTMLElement;
    if (step === undefined || !target.classList.contains("inbox-toggle")) return;
    ev.preventDefault();
    const all = [...ev.currentTarget.querySelectorAll<HTMLElement>(".inbox-toggle")];
    all[Math.max(0, Math.min(all.length - 1, all.indexOf(target) + step))]?.focus();
  };

  return (
    <div className="inbox" onKeyDown={onKeyDown}>
      {[...groups.entries()].map(([role, list]) => (
        <section key={role} aria-labelledby={`role-${role}`} className="inbox-group">
          <h3 id={`role-${role}`} className="inbox-role">
            {role.replace(/_/g, " ")} <span className="note">{list.length} open</span>
          </h3>
          <ul className="inbox-list">
            {list.map((item) => {
              const key = cardKey(item);
              const expanded = openKey === key;
              const due = countdown(item.deadline, clock);
              const result = outcome[key];
              const form = item.answer_schema && typeof item.answer_schema === "object"
                ? answerForm({ ...item, answer_schema: item.answer_schema })
                : null;
              return (
                <li key={key} className="inbox-item" data-testid={`item-${item.open_item_id}`}>
                  <div className="inbox-line">
                    <button
                      type="button"
                      className="inbox-toggle"
                      aria-expanded={expanded}
                      aria-controls={`form-${key}`}
                      onClick={() => setOpenKey(expanded ? null : key)}
                    >
                      {expanded ? <ChevronDown size={16} aria-hidden="true" /> : <ChevronRight size={16} aria-hidden="true" />}
                      <span className="station-id mono">{item.open_item_id}</span>
                    </button>
                    <span className="inbox-q">
                      {item.question ?? item.needed ?? <span className="note">The question is on the envelope, which the API did not return.</span>}
                    </span>
                    <span className="inbox-meta">
                      <code>{item.reason_code}</code>
                      {item.blocking && <StatusChip status="blocking" />}
                      <span className="chip" data-tone={due.late ? "bad" : "quiet"}>
                        <Clock size={13} aria-hidden="true" /> {due.text}
                      </span>
                    </span>
                  </div>
                  {item.needed && item.needed !== item.question && (
                    <p className="inbox-needed text-sm"><span className="text-muted-foreground">What is needed: </span>{item.needed}</p>
                  )}
                  {expanded && (
                    <div id={`form-${key}`} className="inbox-form">
                      {itemLink && <div className="inbox-link">{itemLink(item)}</div>}
                      {result?.state === "applied" ? (
                        <div className="notice" role="status">
                          <StatusChip status="answered" />{" "}
                          {continues
                            ? "Answer recorded. Amber carries on with it below."
                            : result.detail?.recomputed === false
                            ? "Answer recorded. Nothing is re-run automatically: to have a file checked, attach it to a new message."
                            : "Answer sent. The coordinator records the decision; dependent findings recompute and show up in the run."}
                        </div>
                      ) : form ? (
                        <Form
                          idPrefix={key}
                          schema={form.schema}
                          uiSchema={form.uiSchema}
                          widgets={{ document: DocumentWidget }}
                          formContext={{ upload: onUpload }}
                          formData={drafts[key]}
                          onChange={({ formData }) => setDrafts((d) => ({ ...d, [key]: formData as unknown }))}
                          validator={validator}
                          // A person picks every answer: no option is pre-selected from the schema.
                          experimental_defaultFormStateBehavior={{ constAsDefaults: "never", emptyObjectFields: "skipDefaults" }}
                          disabled={busy === key}
                          onSubmit={({ formData }) => void submit(item, formData)}
                          showErrorList={false}
                        >
                          <div className="inbox-actions">
                            <button
                              type="submit"
                              className="btn"
                              data-variant="primary"
                              aria-busy={busy === key}
                              disabled={busy === key || isEmptyAnswer(drafts[key])}
                            >
                              Send answer
                            </button>
                          </div>
                        </Form>
                      ) : (
                        <div className="notice">
                          <Lock size={16} aria-hidden="true" /> The answer schema is held by
                          reference (<code>{String(item.answer_schema)}</code>); the API does not
                          resolve schema refs yet, so this item is answered from its run.
                        </div>
                      )}
                      {result?.state === "rejected" && (
                        <div className="notice" data-tone="bad" role="alert">
                          <strong>Not recorded.</strong> {result.reason ?? "the coordinator rejected the answer"}
                        </div>
                      )}
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
        </section>
      ))}
      {closed.length > 0 && (
        <section className="inbox-group" aria-labelledby="role-closed">
          <h3 id="role-closed" className="inbox-role">
            Closed <span className="note">{closed.length}</span>
          </h3>
          <ul className="inbox-list">
            {closed.map((item) => (
              <li key={cardKey(item)} className="inbox-item inbox-closed" data-testid={`item-${item.open_item_id}`}>
                <div className="inbox-line">
                  <span className="station-id mono">{item.open_item_id}</span>
                  <span className="inbox-q">{item.question ?? item.reason_code}</span>
                  <StatusChip status={item.state} />
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
