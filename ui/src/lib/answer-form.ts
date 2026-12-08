/**
 * Which inputs an open item's answer form shows. Specialists describe answers as JSON Schema, as a
 * short `{field: type}` map, or not at all; this turns each into one schema plus the widgets that
 * suit it (file, date, yes/no, choices, text). Presentation only: the answer is recorded as given.
 */
import type { RJSFSchema, UiSchema } from "@rjsf/utils";

export interface Asked {
  reason_code: string;
  question?: string | null;
  needed?: string | null;
  answer_schema: Record<string, unknown>;
}

type Field = Record<string, unknown>;

const SHORT: Record<string, Field> = {
  string: { type: "string" },
  boolean: { type: "boolean" },
  integer: { type: "integer" },
  number: { type: "number" },
  date: { type: "string", format: "date" },
};

const WANTS_FILE =
  /\b(provide|upload|attach|send|supply|get)\b[^.?]{0,60}\b(document|copy|quote|datasheet|certificate|commitment|letter|file|photo|drawing|schedule)\b|\b(readable|text) copy\b/i;

const choice = (title: string, options: [string, string][]): Field => ({
  type: "string",
  title,
  oneOf: options.map(([value, label]) => ({ const: value, title: label })),
});

const NOTE: Field = { type: "string", title: "Note (optional)" };

function formatChoice(value: string): string {
  const s = value.replace(/_/g, " ");
  return s.charAt(0).toUpperCase() + s.slice(1);
}

function isShort(value: unknown): value is string {
  if (typeof value !== "string") return false;
  if (value in SHORT) return true;
  return value.split("|").map((p) => p.trim()).filter(Boolean).length >= 2;
}

function expandShort(name: string, kind: string): Field {
  if (kind in SHORT) {
    if (kind === "string" && /(^|_)document_id$/.test(name)) {
      return { type: "string", minLength: 1 };
    }
    return SHORT[kind]!;
  }
  const parts = kind.split("|").map((p) => p.trim()).filter(Boolean);
  if (parts.length === 2 && parts.includes("null")) {
    const base = parts.find((p) => p !== "null")!;
    if (base === "date") return { anyOf: [{ type: "string", format: "date" }, { type: "null" }] };
    if (base in SHORT) return { type: [base, "null"] };
  }
  return {
    type: "string",
    enum: parts,
    oneOf: parts.map((v) => ({ const: v, title: formatChoice(v) })),
  };
}

function words(name: string): string {
  const text = name.replace(/_id$/, "").replace(/_usd$/, " (USD)").replace(/_/g, " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** An item with no usable schema: read the kind of answer from what it asks for. */
function fromWords({ reason_code, question, needed }: Asked): Field {
  const asked = `${needed ?? ""}. ${question ?? ""}`;
  if (reason_code === "DOCUMENT_MISSING" || reason_code === "DOCUMENT_STALE" || WANTS_FILE.test(asked)) {
    return {
      type: "object",
      properties: { document_id: { type: "string", minLength: 1, title: "File" }, note: { type: "string", title: "Or answer in words" } },
    };
  }
  const decide = /does (it|this finding) hold\?/i.test(asked)
    ? choice("Your decision", [["claim_holds", "It holds"], ["claim_fails", "It does not hold"]])
    : /^confirm\b/i.test(needed ?? "")
      ? choice("Your decision", [["confirmed", "Confirmed"], ["not_confirmed", "Not confirmed"]])
      : null;
  if (decide) return { type: "object", properties: { outcome: decide, note: NOTE }, required: ["outcome"] };
  return { type: "object", properties: { answer: { type: "string", title: "Your answer" } }, required: ["answer"] };
}

/** `inferred`: the schema was made here from what the item asks, not given by its sender. */
function toSchema(item: Asked): { schema: Field; inferred: boolean } {
  const s = item.answer_schema;
  const entries = Object.entries(s);
  if (entries.length > 0 && entries.every(([, v]) => isShort(v))) {
    const properties = Object.fromEntries(entries.map(([k, v]) => [k, expandShort(k, v as string)]));
    return { schema: { type: "object", properties }, inferred: false };
  }
  const named =
    Object.keys((s.properties as object | undefined) ?? {}).length > 0 ||
    (s.type !== undefined && s.type !== "object") ||
    ["oneOf", "anyOf", "allOf", "enum", "const", "$ref"].some((k) => k in s);
  return named ? { schema: s, inferred: false } : { schema: fromWords(item), inferred: true };
}

export function answerForm(item: Asked): { schema: RJSFSchema; uiSchema: UiSchema } {
  const { schema, inferred } = toSchema(item);
  const uiSchema: UiSchema = {};
  const properties = schema.properties as Record<string, Field> | undefined;
  if (!properties) return { schema: schema as RJSFSchema, uiSchema };
  const shown = Object.fromEntries(
    Object.entries(properties).map(([name, field]) => {
      const out: Field = { title: words(name), ...field };
      if (/(^|_)document_id$/.test(name)) {
        uiSchema[name] = { "ui:widget": "document" };
      } else if (field.type === "boolean") {
        out.oneOf = [{ const: true, title: "Yes" }, { const: false, title: "No" }];
        uiSchema[name] = { "ui:widget": "radio" };
      } else if (inferred && field.oneOf) {
        // two short choices made here; a sender's own list stays a menu
        uiSchema[name] = { "ui:widget": "radio" };
      } else if (!field.oneOf && !field.enum && field.type === "string" && /note|resolution|answer|decision/.test(name)) {
        uiSchema[name] = { "ui:widget": "textarea", "ui:options": { rows: 3 } };
      } else if (name === "currency") {
        uiSchema[name] = { "ui:placeholder": "USD" };
      } else if (name === "unit") {
        uiSchema[name] = { "ui:placeholder": "e.g. lot, kW, %" };
      }
      return [name, out];
    }),
  );
  // what must be answered comes first, the optional note after it
  const required = ((schema.required as string[] | undefined) ?? []).filter((name) => name in shown);
  if (required.length > 0) uiSchema["ui:order"] = [...required, "*"];
  return { schema: { ...schema, properties: shown } as RJSFSchema, uiSchema };
}
