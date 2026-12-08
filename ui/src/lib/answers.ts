/**
 * Carrying on after a question is answered. The API records the answer and re-runs nothing, so the
 * console sends it on as the next message of the conversation that raised the question.
 */
import { chatOf, useThreads } from "./threads";

interface Asked {
  run_id: string;
  reason_code: string;
  from_role?: string | null;
  specialist?: string | null;
  question?: string | null;
  needed?: string | null;
}

/** The answer in words, naming the question it answers. */
export function answerMessage(question: string, answer: Record<string, unknown>): string {
  const end = question.indexOf("?");
  const asked = end > 0 ? question.slice(0, end + 1) : question.slice(0, 200);
  const entries = Object.entries(answer);
  const words = (v: unknown) => (typeof v === "string" ? v : JSON.stringify(v));
  const only = entries.length === 1 ? entries[0]![1] : null;
  const said = typeof only === "string" ? only : entries.map(([k, v]) => `${k.replace(/_/g, " ")}: ${words(v)}`).join("; ");
  return `My answer to "${asked}": ${said}`;
}

/** Queues a recorded answer for its conversation; false when no conversation here raised it. */
export function continueWith(item: Asked, answer: Record<string, unknown>): boolean {
  const { threads, queueAnswer } = useThreads.getState();
  const turn = threads.find((t) => t.chatMode && t.runIds.includes(item.run_id));
  if (!turn) return false;
  queueAnswer({
    chatId: chatOf(turn),
    specialist: item.specialist ?? item.from_role ?? null,
    text: answerMessage(item.question ?? item.needed ?? item.reason_code, answer),
    // a file given as an answer joins the conversation's documents
    documentIds: Object.values(answer).flat().filter((v): v is string => typeof v === "string" && v.startsWith("DOC-")),
  });
  return true;
}
