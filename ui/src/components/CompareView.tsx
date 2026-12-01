/**
 * Two stored results side by side (cloud vs private, agentic vs pipeline, prompt v1 vs v2):
 * run facts first, then findings aligned by `subject_key`. Alignment is a lookup by key; the view
 * scores nothing. Per-field agreement comes from `deployment.compare_runs` (A12-A13) when served.
 */
import type { Envelope, Finding } from "@/contract";
import { StatusChip } from "./StatusChip";

export interface CompareViewProps {
  left: Envelope;
  right: Envelope;
  leftLabel?: string;
  rightLabel?: string;
  findingHref?: (env: Envelope, f: Finding) => string | null;
}

const val = (v: unknown) => (v === null || v === undefined ? "—" : typeof v === "object" ? JSON.stringify(v) : String(v));

const budget = (b: Record<string, unknown>) =>
  Object.entries(b).map(([k, v]) => `${k} ${val(v)}`).join(" · ") || "—";

function runFacts(env: Envelope): [string, React.ReactNode][] {
  return [
    ["status", <StatusChip key="s" status={env.status} />],
    ["specialist", `${env.specialist.id} ${env.specialist.version}`],
    ["mode", env.run.mode],
    ["model", env.model_runtime ? `${env.model_runtime.provider}/${env.model_runtime.model} (${env.model_runtime.location})` : "—"],
    ["prompt", env.run.prompt_version],
    ["rule pack", env.run.rule_pack_version],
    ["duration ms", val(env.run.duration_ms)],
    ["cost estimate", val(env.run.cost_estimate)],
    ["budget used", budget(env.run.budget_used)],
    ["profile hash", <span key="p" className="mono">{env.run.profile_hash.slice(0, 12)}…</span>],
  ];
}

export function CompareView({ left, right, leftLabel = "A", rightLabel = "B", findingHref }: CompareViewProps) {
  const lf = runFacts(left);
  const rf = runFacts(right);
  const keys = [...new Set([...left.findings, ...right.findings].map((f) => f.subject_key))];
  const byKey = (env: Envelope, k: string) => env.findings.filter((f) => f.subject_key === k);
  const cell = (env: Envelope, fs: Finding[]) =>
    fs.length === 0 ? (
      <span className="note">no finding</span>
    ) : (
      fs.map((f) => {
        const href = findingHref?.(env, f);
        const body = (
          <>
            <StatusChip status={f.severity} /> {f.statement}
            {(f.values ?? []).map((v) => (
              <div key={v.field} className="cmp-value">
                <span className="mono">{v.field}</span> {val(v.value)} {v.unit ?? ""}
              </div>
            ))}
          </>
        );
        return (
          <div key={f.finding_id} className="cmp-finding">
            {href ? <a href={href}>{body}</a> : body}
          </div>
        );
      })
    );
  return (
    <div className="compare">
      <table className="ledger">
        <thead>
          <tr>
            <th className="station">field</th>
            <th>{leftLabel} <span className="mono">{left.result_id}</span></th>
            <th>{rightLabel} <span className="mono">{right.result_id}</span></th>
          </tr>
        </thead>
        <tbody>
          {lf.map(([k, v], i) => (
            <tr key={k}>
              <td className="station">{k}</td>
              <td>{v}</td>
              <td>{rf[i]?.[1]}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <table className="ledger">
        <thead>
          <tr>
            <th className="station">subject</th>
            <th>{leftLabel}</th>
            <th>{rightLabel}</th>
          </tr>
        </thead>
        <tbody>
          {keys.length === 0 ? (
            <tr><td colSpan={3} className="note">Neither result has findings.</td></tr>
          ) : (
            keys.map((k) => (
              <tr key={k} data-testid={`cmp-${k}`}>
                <td className="station">{k}</td>
                <td>{cell(left, byKey(left, k))}</td>
                <td>{cell(right, byKey(right, k))}</td>
              </tr>
            ))
          )}
        </tbody>
      </table>
    </div>
  );
}
