/**
 * Citation boxes over a rendered page. `bbox` is (x0, top, x1, bottom) in PDF points, top-left
 * origin (Locator, L-4); `scale` is rendered pixels per point. A citation with no bbox is not
 * drawn (the side panel still lists it).
 */
export interface OverlayBox {
  id: string;
  bbox: readonly unknown[] | null;
  label: string;
  verified: boolean;
}

const PAD = 3;

export function BboxOverlay({
  boxes,
  scale,
  activeId,
  onSelect,
}: {
  boxes: OverlayBox[];
  scale: number;
  activeId: string | null;
  onSelect?: (id: string) => void;
}) {
  return (
    <div className="bbox-layer" aria-label="Cited regions">
      {boxes.map((b) => {
        if (!b.bbox || b.bbox.length !== 4) return null;
        const [x0, top, x1, bottom] = b.bbox.map(Number) as [number, number, number, number];
        const active = b.id === activeId;
        return (
          <button
            key={b.id}
            type="button"
            className="bbox"
            data-active={active || undefined}
            data-verified={b.verified}
            data-testid={`bbox-${b.id}`}
            aria-pressed={active}
            aria-label={`Citation: ${b.label}`}
            title={b.label}
            onClick={() => onSelect?.(b.id)}
            style={{
              // 3px of air around the locator so the mark never covers the glyphs it cites
              left: x0 * scale - PAD,
              top: top * scale - PAD,
              width: Math.max(2, (x1 - x0) * scale) + 2 * PAD,
              height: Math.max(2, (bottom - top) * scale) + 2 * PAD,
            }}
          />
        );
      })}
    </div>
  );
}
