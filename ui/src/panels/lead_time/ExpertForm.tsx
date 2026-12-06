/** Expert estimate guidance panel surfaced when EXPERT_ESTIMATE_NEEDED open items exist. */
import type { LtExpertPromptView } from "./selectors";

export function ExpertForm({ items }: { items: LtExpertPromptView[] }) {
  if (items.length === 0) return null;
  return (
    <section className="card" data-testid="lt-expert-form">
      <h4>Expert Estimate Guidance (P10 / P50 / P90 Weeks)</h4>
      {items.map((item) => (
        <div key={item.openItemId} data-testid={`expert-${item.openItemId}`}>
          <div>
            <strong>{item.question}</strong>
            {item.classKey && <span> (Class: {item.classKey})</span>}
          </div>
          {item.helpLines.length > 0 && (
            <ul>
              {item.helpLines.map((line) => (
                <li key={line}>{line}</li>
              ))}
            </ul>
          )}
        </div>
      ))}
    </section>
  );
}
