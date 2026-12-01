"use client";
/** Award readiness (DOC1 F14): rendered from the server's readiness view model. */
import { useParams } from "next/navigation";
import { ErrorNotice, Loading, NotServed } from "@/components/Notices";
import { RouteNotServed, useReadiness } from "@/lib/api";

export default function ReadinessPage() {
  const { id } = useParams<{ id: string }>();
  const packageId = decodeURIComponent(id);
  const q = useReadiness(packageId);
  return (
    <main className="page">
      <header className="page-head">
        <div>
          <h1>Readiness</h1>
          <p className="sub">
            Package <span className="mono">{packageId}</span>: blocking items, leveled ranges, commercial-risk strip, delivery vs
            need-by, compliance counts. No award is pre-selected.
          </p>
        </div>
      </header>
      {q.isLoading ? (
        <Loading label="Loading readiness" />
      ) : q.error instanceof RouteNotServed ? (
        <NotServed what="The readiness view model" route={`GET /v1/packages/${packageId}/readiness`} />
      ) : q.error ? (
        <ErrorNotice error={q.error} />
      ) : (
        <pre className="trace-payload" style={{ paddingLeft: 14 }}>{JSON.stringify(q.data, null, 2)}</pre>
      )}
    </main>
  );
}
