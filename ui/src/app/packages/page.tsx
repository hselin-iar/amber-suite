"use client";
/** Readiness entry: open a package's award-readiness view by its id. */
import { useRouter } from "next/navigation";
import { useState } from "react";
import { readinessHref } from "@/lib/links";

export default function PackagesPage() {
  const router = useRouter();
  const [id, setId] = useState("");
  const [hint, setHint] = useState<string | null>(null);
  return (
    <main className="page">
      <header className="page-head">
        <div>
          <h1>Readiness</h1>
          <p className="sub">Award readiness is per package: blocking items, leveled ranges, delivery vs need-by, compliance counts.</p>
        </div>
      </header>
      <form
        className="tools"
        style={{ display: "flex", gap: 8, alignItems: "flex-end" }}
        onSubmit={(e) => {
          e.preventDefault();
          if (!id) return setHint("Type a package id (the request's package_id).");
          router.push(readinessHref(id));
        }}
      >
        <label className="field">
          Package id
          <input className="input mono" value={id} onChange={(e) => setId(e.target.value.trim())} placeholder="P-…" />
        </label>
        <button type="submit" className="btn" data-variant="primary">Open readiness</button>
        {hint && <span className="note" role="status">{hint}</span>}
      </form>
    </main>
  );
}
