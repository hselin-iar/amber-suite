import type { ChatArtifact, PackageDocument } from "@/lib/api";

const esc = (value: string) => value.replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]!));

async function evidenceImage(artifact: ChatArtifact): Promise<string | null> {
  if (!/^ART-[A-Z0-9]+$/.test(artifact.artifact_id)) return null;
  try {
    const response = await fetch(`/api/v1/artifacts/${artifact.artifact_id}`, { credentials: "same-origin" });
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
  rendered: HTMLElement, title: string, date: string, artifacts: ChatArtifact[], documents: PackageDocument[],
): Promise<Blob> {
  const content = rendered.cloneNode(true) as HTMLElement;
  const names = new Map(documents.map((document) => [document.document_id, document.title]));
  // Keep only the structural elements produced by the existing Markdown renderer.
  const allowed = new Set(["DIV", "P", "H1", "H2", "H3", "H4", "H5", "H6", "TABLE", "THEAD", "TBODY", "TR", "TH", "TD", "UL", "OL", "LI", "BLOCKQUOTE", "STRONG", "EM", "CODE", "PRE", "SPAN", "BR"]);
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
    node.nodeValue = (node.nodeValue ?? "").replace(/\bDOC-[A-Z0-9-]+\b/g, (id) => names.get(id) ?? "Source document");
  }
  const crops = await Promise.all(artifacts.map(async (artifact) => {
    const name = names.get(artifact.document_id ?? "") ?? "Source document";
    const description = artifact.caption?.replace(/\bDOC-[A-Z0-9-]+\b/g, () => name) ?? "";
    const caption = esc(`${name}, page ${artifact.page ?? 1}${description ? ` · ${description}` : ""}`);
    const image = await evidenceImage(artifact);
    const html = `<figure>${image ? `<img src="${esc(image)}" alt="">` : "<p>Evidence crop unavailable.</p>"}<figcaption>${caption}</figcaption></figure>`;
    return { artifact, name, html };
  }));
  const appendix: string[] = [];
  const blocks = [...content.querySelectorAll("p, li, table")];
  for (const { artifact, name, html } of crops) {
    const anchor = blocks.find((block) => {
      const text = block.textContent ?? "";
      return artifact.finding_id ? text.includes(artifact.finding_id) :
        name !== "Source document" && text.includes(name) &&
        new RegExp(`(?:page|p\\.)\\s*${artifact.page ?? 1}\\b`, "i").test(text);
    });
    if (anchor) anchor.insertAdjacentHTML("afterend", html);
    else appendix.push(html);
  }
  return new Blob([`<!doctype html><html lang="en"><meta charset="utf-8"><title>Amber assessment</title><style>
  @page { margin: 16mm; } body { max-width: 900px; margin: 2rem auto; padding: 0 1rem; color: #182029; font: 15px/1.55 system-ui, sans-serif; overflow-wrap: anywhere; }
  h1,h2,h3,h4 { break-after: avoid; line-height: 1.2; } p,li { orphans: 3; widows: 3; }
  table { width: 100%; border-collapse: collapse; table-layout: fixed; } thead { display: table-header-group; }
  td,th { padding: .4rem; border: 1px solid #afbac4; vertical-align: top; } figure { break-inside: avoid; display: flow-root; }
  figure img { float: left; width: min(48%, 380px); height: auto; margin: 0 1rem .5rem 0; }
  </style><main><h1>Amber assessment</h1><p>${esc(title)}</p><p>${esc(date)}</p>
  ${content.innerHTML}${appendix.length ? `<h2>Evidence crops</h2>${appendix.join("")}` : ""}</main></html>`],
  { type: "text/html;charset=utf-8" });
}
