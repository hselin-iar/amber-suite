/** Need-by ribbon reusing DeliveryBands (shows dates vs needed_by_date or explicit withheld note). */
import { DeliveryBands } from "@/components/DeliveryBands";
import type { LtItemTab } from "./selectors";

export function NeedbyRibbon({ tab }: { tab: LtItemTab }) {
  return (
    <div className="card" data-testid="lt-needby-ribbon">
      <DeliveryBands rows={[tab.deliveryRow]} width={640} />
    </div>
  );
}
