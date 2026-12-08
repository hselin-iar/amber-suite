import type { Envelope } from "@/contract";
import type { ChatArtifact, PackageDocument } from "@/lib/api";

export interface ReportOptions {
  envelopes?: readonly Envelope[];
  effort?: string;
  projectId?: string;
  runId?: string;
  allowedDocumentIds?: readonly string[];
}

const esc = (value: string) => value.replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]!));

const INTERNAL_PAREN_RE = /\s*\((?:F|OI|RUN|RES|CHAT|EV|NODE)-[A-Z0-9-]+\)/g;
const OPAQUE_ID_RE = /\b(?:F|OI|RUN|RES|CHAT|EV|NODE)-[A-Z0-9-]+\b/g;

function cleanProse(text: string, names: Map<string, string>, artTitles: Map<string, string>): string {
  return text
    .replace(/\[\[(ART-[A-Z0-9]+)\]\]/g, (_m, id: string) => artTitles.get(id) ?? "Evidence excerpt")
    .replace(/\[\[(DOC-[A-Z0-9-]+)(?:\s*(?:,?\s*p\.?|page)\s*(\d+))?\]\]/gi, (_m, docId: string, pg?: string) => {
      const title = names.get(docId) ?? "Source document";
      return pg ? `${title}, p.${pg}` : title;
    })
    .replace(/\bDOC-[A-Z0-9-]+\b/g, (id) => names.get(id) ?? "Source document")
    .replace(/\bART-[A-Z0-9]+\b/g, (id) => artTitles.get(id) ?? "Evidence excerpt")
    .replace(INTERNAL_PAREN_RE, "")
    .replace(OPAQUE_ID_RE, "")
    .replace(/[ \t]{2,}/g, " ");
}

async function evidenceImage(artifact: ChatArtifact, options?: ReportOptions): Promise<string | null> {
  if (!/^ART-[A-Z0-9]+$/.test(artifact.artifact_id)) return null;
  const query = new URLSearchParams();
  if (options?.projectId) query.set("project_id", options.projectId);
  if (options?.runId) query.set("run_id", options.runId);
  const qs = query.toString();
  const path = qs ? `/api/v1/artifacts/${artifact.artifact_id}?${qs}` : `/api/v1/artifacts/${artifact.artifact_id}`;
  try {
    const response = await fetch(path, { credentials: "same-origin" });
    if (!response.ok || response.headers.get("content-type")?.split(";")[0] !== "image/png") return null;
    const blob = await response.blob();
    return await new Promise<string | null>((resolve) => {
      const reader = new FileReader();
      reader.onload = () => resolve(typeof reader.result === "string" ? reader.result : null);
      reader.onerror = () => resolve(null);
      reader.readAsDataURL(blob);
    });
  } catch {
    return null;
  }
}

export async function buildReport(
  rendered: HTMLElement,
  title: string,
  date: string,
  artifacts: ChatArtifact[],
  documents: PackageDocument[],
  options?: ReportOptions,
): Promise<Blob> {
  const content = rendered.cloneNode(true) as HTMLElement;
  const names = new Map(documents.map((doc) => [doc.document_id, doc.title]));
  const allowedDocs = new Set(
    options?.allowedDocumentIds ?? documents.map((doc) => doc.document_id),
  );

  // Deduplicate artifacts cleanly without mutating the caller's list.
  const uniqueArtifacts: ChatArtifact[] = [];
  const seenArtIds = new Set<string>();
  for (const art of artifacts) {
    if (seenArtIds.has(art.artifact_id)) continue;
    seenArtIds.add(art.artifact_id);
    uniqueArtifacts.push(art);
  }
  const artTitles = new Map(
    uniqueArtifacts.map((art) => {
      const name = names.get(art.document_id ?? "") ?? "Source document";
      return [art.artifact_id, `${name}, p.${art.page ?? 1}`];
    }),
  );

  // Capture citation markers and finding references per block BEFORE stripping attributes/IDs.
  const blockList = [...content.querySelectorAll("p, li, tr, table")];
  const blockFindingIds = new Map<Element, Set<string>>();
  const blockArtIds = new Map<Element, Set<string>>();
  const blockDocPages = new Map<Element, { docId: string; page: number }[]>();
  const citedDocPages: { block: Element | null; docId: string; page: number }[] = [];

  for (const chip of content.querySelectorAll("[data-cite-doc], [data-cite-art]")) {
    const artId = chip.getAttribute("data-cite-art");
    const docId = chip.getAttribute("data-cite-doc");
    const pageRaw = chip.getAttribute("data-cite-page");
    const page = pageRaw ? Number(pageRaw) || 1 : 1;
    const hostBlock = chip.closest("tr, li, p, div");
    if (hostBlock) {
      if (artId) {
        const set = blockArtIds.get(hostBlock) ?? new Set<string>();
        set.add(artId);
        blockArtIds.set(hostBlock, set);
      }
      if (docId) {
        const arr = blockDocPages.get(hostBlock) ?? [];
        arr.push({ docId, page });
        blockDocPages.set(hostBlock, arr);
        citedDocPages.push({ block: hostBlock, docId, page });
      }
    }
    const label = docId
      ? `[${names.get(docId) ?? "Source document"}, p.${page}]`
      : artId
        ? `[${artTitles.get(artId) ?? "Evidence excerpt"}]`
        : chip.textContent ?? "";
    const span = document.createElement("span");
    span.textContent = label;
    chip.replaceWith(span);
  }

  for (const block of blockList) {
    const rawText = block.textContent ?? "";
    const fMatches = rawText.match(/\bF-[A-Z0-9-]+\b/g);
    if (fMatches) {
      blockFindingIds.set(block, new Set(fMatches));
    }
  }

  // Keep only safe structural elements produced by the Markdown renderer.
  const allowed = new Set([
    "DIV", "P", "H1", "H2", "H3", "H4", "H5", "H6",
    "TABLE", "THEAD", "TBODY", "TR", "TH", "TD",
    "UL", "OL", "LI", "BLOCKQUOTE", "STRONG", "EM", "CODE", "PRE", "SPAN", "BR",
  ]);
  for (const node of content.querySelectorAll("*")) {
    if (!allowed.has(node.tagName)) {
      node.replaceWith(document.createTextNode(node.textContent ?? ""));
    } else {
      for (const attribute of [...node.attributes]) node.removeAttribute(attribute.name);
    }
  }

  const walker = document.createTreeWalker(content, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const node = walker.currentNode;
    node.nodeValue = cleanProse(node.nodeValue ?? "", names, artTitles);
  }

  const crops = await Promise.all(
    uniqueArtifacts.map(async (artifact) => {
      const authorizedDoc =
        !artifact.document_id ||
        allowedDocs.size === 0 ||
        allowedDocs.has(artifact.document_id);
      if (!authorizedDoc) {
        return {
          artifact,
          name: "Authorized documents",
          html: '<figure class="crop-figure"><p class="crop-missing">Evidence crop unavailable (outside authorized scope).</p></figure>',
          hasImage: false,
        };
      }
      const name = names.get(artifact.document_id ?? "") ?? "Source document";
      const description = cleanProse(artifact.caption ?? "", names, artTitles).trim();
      const caption = esc(`${name}, page ${artifact.page ?? 1}${description ? ` · ${description}` : ""}`);
      const image = await evidenceImage(artifact, options);
      const html = `<figure class="crop-figure">${image ? `<img src="${esc(image)}" alt="${caption}">` : '<p class="crop-missing">Evidence crop unavailable.</p>'}<figcaption>${caption}</figcaption></figure>`;
      return { artifact, name, html, hasImage: Boolean(image) };
    }),
  );

  const appendix: string[] = [];
  const blocks = [...content.querySelectorAll("p, li, table")];
  const coveredDocPages = new Set(
    crops
      .filter((c) => c.artifact.document_id)
      .map((c) => `${c.artifact.document_id}:${c.artifact.page ?? 1}`),
  );

  for (const { artifact, name, html } of crops) {
    const anchor = blocks.find((block) => {
      if (blockArtIds.get(block)?.has(artifact.artifact_id)) return true;
      if (artifact.finding_id && blockFindingIds.get(block)?.has(artifact.finding_id)) return true;
      const docPages = blockDocPages.get(block);
      if (
        docPages?.some(
          (dp) => dp.docId === artifact.document_id && dp.page === (artifact.page ?? 1),
        )
      ) {
        return true;
      }
      const text = block.textContent ?? "";
      return artifact.finding_id
        ? text.includes(artifact.finding_id)
        : name !== "Source document" &&
          text.includes(name) &&
          new RegExp(`(?:page|p\\.)\\s*${artifact.page ?? 1}\\b`, "i").test(text);
    });
    if (anchor) anchor.insertAdjacentHTML("afterend", html);
    else appendix.push(html);
  }

  // Explicitly surface cited pages that have no cropped excerpt image without fabricating or shrinking whole pages.
  const uncroppedSeen = new Set<string>();
  for (const cite of citedDocPages) {
    const key = `${cite.docId}:${cite.page}`;
    if (coveredDocPages.has(key) || uncroppedSeen.has(key)) continue;
    uncroppedSeen.add(key);
    const docName = names.get(cite.docId) ?? "Source document";
    const noteHtml = `<p class="cite-missing">Evidence excerpt unavailable: ${esc(docName)}, page ${cite.page} was cited directly without a cropped region image.</p>`;
    if (cite.block && cite.block.parentNode) {
      const target = cite.block.tagName === "TR" ? cite.block.closest("table") ?? cite.block : cite.block;
      target.insertAdjacentHTML("afterend", noteHtml);
    } else {
      appendix.push(noteHtml);
    }
  }

  const envelopes = options?.envelopes ?? [];
  const checksRows = envelopes.flatMap((env) =>
    env.checks_run.map((chk) => ({
      id: chk.check_id,
      result: chk.result,
      location: cleanProse(chk.location ?? "", names, artTitles),
      message: cleanProse(chk.message ?? "", names, artTitles),
    })),
  );
  const findingRows = envelopes.flatMap((env) => {
    const evMap = new Map(env.evidence.map((e) => [e.evidence_id, e]));
    return env.findings.map((f) => {
      const citations = f.evidence_ids
        .map((id) => evMap.get(id))
        .filter((e): e is NonNullable<typeof e> => Boolean(e))
        .map((e) => {
          const title = e.document_id ? (names.get(e.document_id) ?? "Source document") : "Web / external source";
          const pg = (e.locator as { page?: number } | undefined)?.page;
          return pg ? `${title}, p.${pg}` : title;
        });
      return {
        statement: cleanProse(f.statement ?? "", names, artTitles),
        severity: f.severity,
        citations: [...new Set(citations)].join("; "),
      };
    });
  });
  const openItems = envelopes.flatMap((env) =>
    env.open_items.map((oi) => ({
      question: cleanProse(oi.question ?? oi.needed ?? oi.reason_code, names, artTitles),
      needed: cleanProse(oi.needed ?? "", names, artTitles),
      blocking: oi.blocking,
      ownerRole: oi.owner_role.replace(/_/g, " "),
    })),
  );

  const docsSection = documents.length > 0
    ? `<section aria-label="Reviewed documents"><h2>Reviewed Documents &amp; Scope</h2><table><thead><tr><th>Document</th><th>Type</th><th>Pages</th></tr></thead><tbody>${documents
        .map(
          (doc) =>
            `<tr><td>${esc(doc.title)}</td><td>${esc(doc.doc_type ?? "document")}</td><td>${doc.pages}</td></tr>`,
        )
        .join("")}</tbody></table></section>`
    : "";

  const checksSection = (checksRows.length > 0 || findingRows.length > 0)
    ? `<section aria-label="Requirements and assessment checks"><h2>Requirements &amp; Assessment Results</h2>${
        checksRows.length > 0
          ? `<table><thead><tr><th>Check</th><th>Scope</th><th>Result</th><th>Details</th></tr></thead><tbody>${checksRows
              .map(
                (c) =>
                  `<tr><td>${esc(c.id)}</td><td>${esc(c.location || "Package")}</td><td>${esc(c.result)}</td><td>${esc(c.message)}</td></tr>`,
              )
              .join("")}</tbody></table>`
          : ""
      }${
        findingRows.length > 0
          ? `<table><thead><tr><th>Finding / Conclusion</th><th>Severity</th><th>Source Citations</th></tr></thead><tbody>${findingRows
              .map(
                (f) =>
                  `<tr><td>${esc(f.statement)}</td><td>${esc(f.severity)}</td><td>${esc(f.citations || "Unverified")}</td></tr>`,
              )
              .join("")}</tbody></table>`
          : ""
      }</section>`
    : "";

  const gapsSection = envelopes.length > 0
    ? `<section aria-label="Outstanding decisions and gaps"><h2>Outstanding Decisions &amp; Evidence Gaps</h2>${
        openItems.length > 0
          ? `<table><thead><tr><th>Question / Decision</th><th>Owner</th><th>Priority</th><th>Needed</th></tr></thead><tbody>${openItems
              .map(
                (oi) =>
                  `<tr><td>${esc(oi.question)}</td><td>${esc(oi.ownerRole)}</td><td>${oi.blocking ? "Blocking" : "Advisory"}</td><td>${esc(oi.needed)}</td></tr>`,
              )
              .join("")}</tbody></table>`
          : "<p>No outstanding decisions or unresolved evidence gaps recorded.</p>"
      }</section>`
    : "";

  const metaBits = [
    `<dt>Request</dt><dd>${esc(title)}</dd>`,
    `<dt>Generated</dt><dd>${esc(date)}</dd>`,
    options?.effort ? `<dt>Assessment Effort</dt><dd>${esc(options.effort)}</dd>` : "",
    documents.length > 0 ? `<dt>Authorized Documents</dt><dd>${documents.length}</dd>` : "",
  ].filter(Boolean).join("");

  return new Blob(
    [
      `<!doctype html><html lang="en"><meta charset="utf-8"><title>${esc(`Amber Assessment — ${title.slice(0, 72)}`)}</title><style>
  @page { size: letter; margin: 16mm; }
  body { max-width: 920px; margin: 2rem auto; padding: 0 1.25rem; color: #182029; font: 15px/1.6 system-ui, -apple-system, sans-serif; overflow-wrap: anywhere; }
  .report-head { border-bottom: 2px solid #cbd5e1; padding-bottom: 1rem; margin-bottom: 1.5rem; }
  .meta { display: grid; grid-template-columns: max-content 1fr; gap: .35rem 1.25rem; margin: .75rem 0 0; font-size: .92rem; }
  .meta dt { font-weight: 600; color: #475569; }
  .meta dd { margin: 0; }
  section { margin-top: 1.75rem; }
  h1, h2, h3, h4 { break-after: avoid; line-height: 1.25; color: #0f172a; }
  p, li { orphans: 3; widows: 3; }
  table { width: 100%; border-collapse: collapse; table-layout: auto; margin: 1rem 0; }
  thead { display: table-header-group; }
  tr { break-inside: avoid; }
  td, th { padding: .45rem .55rem; border: 1px solid #cbd5e1; vertical-align: top; text-align: left; overflow-wrap: anywhere; word-break: break-word; }
  th { background: #f8fafc; font-weight: 600; }
  figure.crop-figure { break-inside: avoid; margin: 1rem 0; padding: .75rem; border: 1px solid #cbd5e1; border-radius: 6px; background: #f8fafc; }
  figure.crop-figure img { display: block; max-width: 100%; max-height: 360px; width: auto; height: auto; object-fit: contain; margin: 0 0 .5rem; }
  figcaption { font-size: .88rem; color: #475569; }
  .crop-missing, .cite-missing { font-size: .9rem; color: #64748b; font-style: italic; margin: .5rem 0; }
  </style><main><header class="report-head"><h1>Amber Assessment Report</h1><dl class="meta">${metaBits}</dl></header>
  <article aria-label="Assessment findings">${content.innerHTML}</article>
  ${docsSection}${checksSection}${gapsSection}${appendix.length ? `<section aria-label="Evidence crops"><h2>Evidence Crops</h2>${appendix.join("")}</section>` : ""}</main></html>`,
    ],
    { type: "text/html;charset=utf-8" },
  );
}
