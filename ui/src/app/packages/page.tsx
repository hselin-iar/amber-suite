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
      <section className="notice" aria-label="What this view needs">
        <div>
          <strong>Readiness reads one package at a time.</strong> It shows the blocking items, the leveled price range with its
          drivers, delivery against need-by and the compliance counts, each from the stored results of that package. The API
          route that lists a package&apos;s stored results (<code>GET /v1/packages/&#123;id&#125;/readiness</code>) is not served on
          every deployment; when it is missing the view says so instead of guessing, and the same findings stay readable on each run.
        </div>
      </section>
    </main>
  );
}
