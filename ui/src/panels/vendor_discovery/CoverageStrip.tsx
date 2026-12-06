/** Neutral registry coverage strip (always neutral grey, never error red). */
export function CoverageStrip({ notes }: { notes: string[] }) {
  if (notes.length === 0) return null;
  return (
    <aside className="card" data-testid="vd-coverage-strip" data-tone="quiet">
      {notes.map((n, idx) => (
        <p key={idx} className="note">
          {n}
        </p>
      ))}
    </aside>
  );
}
