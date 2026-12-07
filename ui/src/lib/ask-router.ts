/**
 * Demo stand-in router for "Ask Amber" (console only, deterministic, no model).
 *
 * Amber the generalist, which turns a sentence into a plan, is another track's product; the
 * backend here has no natural-language planner. So the console maps the handler's words to one
 * route the API publishes, by keyword, and shows exactly what it picked before anything is sent.
 * The prompt text itself travels only as the request's label; nothing here reads meaning into it
 * beyond the keyword table below, and nothing is ever written on the specialists' behalf.
 */
import type { ServedRoute } from "./served-routes";

export type Size = "small" | "medium" | "large";

export interface Intent {
  /** specialist id, or `suite` for a plan template */
  target: string;
  /** what the handler sees in the "can route" list */
  label: string;
  words: RegExp[];
}

/** Order breaks ties: the whole package first, then the specialists in the console's order. */
export const INTENTS: Intent[] = [
  {
    target: "suite",
    label: "Assess a whole package (plan template)",
    words: [/\bassess\b/, /\breadiness\b/, /\bwhole package\b/, /\bfull package\b/, /\bevery(thing| specialist)\b/, /\ball specialists\b/, /\bend[- ]to[- ]end\b/],
  },
  {
    target: "bid_leveling",
    label: "Level bids and quotes",
    words: [/\bbids?\b/, /\blevel(l?ing)?\b/, /\bquotes?\b/, /\bbidders?\b/, /\bprices?\b/, /\bscope gaps?\b/],
  },
  {
    target: "spec_submittal_compliance",
    label: "Check specs and submittals",
    words: [/\bspecs?\b/, /\bspecification/, /\bsubmittals?\b/, /\bcompl(y|iance|iant)\b/],
  },
  {
    target: "schedule_delivery_risk",
    label: "Schedule and delivery risk",
    words: [/\bschedules?\b/, /\bdelivery\b/, /\bdelays?\b/, /\bcritical path\b/, /\bslip/, /\bneed[- ]by\b/, /\brisks?\b/],
  },
  {
    target: "lead_time_prediction",
    label: "Lead times",
    words: [/\blead[- ]times?\b/, /\bhow long\b/, /\barriv/, /\bship(s|ping)?\b/, /\bweeks\b/],
  },
  {
    target: "product_discovery",
    label: "Find products that meet a spec",
    words: [/\bproducts?\b/, /\balternates?\b/, /\bsubstitut/, /\bmodel numbers?\b/],
  },
  {
    target: "vendor_discovery",
    label: "Find vendors",
    words: [/\bvendors?\b/, /\bsuppliers?\b/, /\bdistributors?\b/, /\bdealers?\b/],
  },
  {
    target: "vendor_prequalification",
    label: "Pre-qualify vendors",
    words: [/\bpre-?qual/, /\binsurance\b/, /\blicen[cs]e/, /\bbond(s|ing)?\b/, /\bvet(ting)?\b/],
  },
  {
    target: "reviewer_challenger",
    label: "Review and challenge findings",
    words: [/\breview\b/, /\bchallenge\b/, /\bdouble[- ]check\b/, /\bsecond opinion\b/],
  },
];

const SMALL = [/\bquick(ly)?\b/, /\bsmall\b/, /\bjust\b/, /\bonly\b/];
const LARGE = [/\bfull\b/, /\bdeep\b/, /\blarge\b/, /\bthorough(ly)?\b/, /\beverything\b/, /\bwhole\b/, /\bend[- ]to[- ]end\b/];

export interface RouteChoice {
  route: ServedRoute;
  size: Size;
  /** the words in the prompt that decided it, as typed */
  matched: string[];
  /** specialists the words pointed at that this API does not serve */
  unserved: string[];
}

export type RouteOutcome =
  | { ok: true; choice: RouteChoice }
  | { ok: false; reason: "empty" | "no-match" | "not-served"; unserved: string[] };

function hits(text: string, words: RegExp[]): string[] {
  const out: string[] = [];
  for (const w of words) {
    const m = w.exec(text);
    if (m) out.push(m[0]);
  }
  return out;
}

export function sizeOf(prompt: string): Size {
  const t = prompt.toLowerCase();
  if (hits(t, LARGE).length > 0) return "large";
  if (hits(t, SMALL).length > 0) return "small";
  return "medium";
}

/** The route this API serves for one intent target (first published wins). */
export function routeFor(target: string, routes: readonly ServedRoute[]): ServedRoute | undefined {
  return target === "suite"
    ? routes.find((r) => r.kind === "suite")
    : routes.find((r) => r.kind === "tool" && r.specialist === target);
}

export function routePrompt(prompt: string, routes: readonly ServedRoute[]): RouteOutcome {
  const text = prompt.trim().toLowerCase();
  if (text === "") return { ok: false, reason: "empty", unserved: [] };
  const scored = INTENTS.map((intent, order) => ({ intent, order, matched: hits(text, intent.words) }))
    .filter((s) => s.matched.length > 0)
    .sort((a, b) => b.matched.length - a.matched.length || a.order - b.order);
  if (scored.length === 0) return { ok: false, reason: "no-match", unserved: [] };
  const unserved = scored.filter((s) => !routeFor(s.intent.target, routes)).map((s) => s.intent.target);
  const best = scored.find((s) => routeFor(s.intent.target, routes));
  if (!best) return { ok: false, reason: "not-served", unserved };
  return {
    ok: true,
    choice: { route: routeFor(best.intent.target, routes)!, size: sizeOf(text), matched: best.matched, unserved },
  };
}

/** What the stand-in can route on this API: one line per intent with a served route. */
export function routable(routes: readonly ServedRoute[]): { intent: Intent; route: ServedRoute }[] {
  return INTENTS.flatMap((intent) => {
    const route = routeFor(intent.target, routes);
    return route ? [{ intent, route }] : [];
  });
}
