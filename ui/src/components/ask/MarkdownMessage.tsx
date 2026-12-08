"use client";
/**
 * Structured GFM Markdown renderer with inline hoverable visual citations.
 * Zero external CDN dependencies: builds clean tables, headings, lists, blockquotes,
 * code blocks, bold/italic/code spans, and HoverCard popups for ART-* and DOC-* citations.
 */
import { ExternalLink, Eye, FileText, ImageIcon } from "lucide-react";
import Link from "next/link";
import { Fragment, type ReactNode } from "react";
import { Badge } from "@/components/ui/badge";
import { HoverCard, HoverCardContent, HoverCardTrigger } from "@/components/ui/hover-card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { artifactUrl, documentPagePngUrl, type ChatArtifact, type PackageDocument } from "@/lib/api";

export interface CitationTarget {
  document_id: string;
  page: number;
}

interface MarkdownMessageProps {
  text: string;
  streaming?: boolean;
  artifacts?: ChatArtifact[];
  documents?: PackageDocument[] | null;
  onOpenEvidence?: (t: CitationTarget) => void;
}

function CitationChip({
  token,
  artifacts,
  documents,
  onOpenEvidence,
}: {
  token: string;
  artifacts: ChatArtifact[];
  documents?: PackageDocument[] | null;
  onOpenEvidence?: (t: CitationTarget) => void;
}) {
  const artMatch = token.match(/\b(ART-[A-Z0-9]+)\b/);
  const docMatch = token.match(/\b(DOC-[A-Z0-9-]+)(?:\s*(?:,?\s*p\.?|page)\s*(\d+))?\b/i);

  const artId = artMatch?.[1];
  const matchedArt = artId
    ? artifacts.find((a) => a.artifact_id === artId)
    : docMatch
      ? artifacts.find(
          (a) => a.document_id === docMatch[1] && (!docMatch[2] || a.page === Number(docMatch[2])),
        )
      : undefined;

  const docId = matchedArt?.document_id ?? docMatch?.[1];
  const page = matchedArt?.page ?? (docMatch?.[2] ? Number(docMatch[2]) : 1);
  const docMeta = docId ? documents?.find((d) => d.document_id === docId) : undefined;
  const imgSrc = matchedArt ? (matchedArt.url || artifactUrl(matchedArt.artifact_id)) : docId ? documentPagePngUrl(docId, page) : null;

  const label = matchedArt
    ? `p.${page} crop`
    : docId
      ? `${docMeta?.title ? docMeta.title.slice(0, 18) : docId.slice(0, 10)} · p.${page}`
      : artId ?? token;

  return (
    <HoverCard openDelay={70} closeDelay={120}>
      <HoverCardTrigger asChild>
        <button
          type="button"
          data-cite-art={matchedArt?.artifact_id}
          data-cite-doc={docId}
          data-cite-page={docId ? String(page) : undefined}
          className="mx-0.5 inline-flex cursor-pointer items-center gap-1 rounded-full border border-primary/35 bg-primary/10 px-2 py-0.5 align-baseline font-mono text-[11px] font-medium text-primary transition-colors hover:bg-primary/20 focus:outline-none focus:ring-1 focus:ring-primary"
          onClick={() => {
            if (docId && onOpenEvidence) onOpenEvidence({ document_id: docId, page });
          }}
        >
          {matchedArt ? <ImageIcon className="size-3 shrink-0" aria-hidden="true" /> : <FileText className="size-3 shrink-0" aria-hidden="true" />}
          <span>{label}</span>
        </button>
      </HoverCardTrigger>
      <HoverCardContent side="top" align="start" className="w-80 overflow-hidden rounded-xl border-border/80 bg-popover p-0 shadow-2xl">
        <div className="flex items-center justify-between gap-2 border-b bg-muted/40 px-3 py-2 text-xs">
          <div className="flex min-w-0 items-center gap-1.5">
            <Badge variant="secondary" className="rounded-md px-1.5 py-0 font-mono text-[10px]">
              {docId ?? artId}
            </Badge>
            <span className="text-muted-foreground">Page {page}</span>
          </div>
          {matchedArt?.artifact_id && (
            <span className="truncate font-mono text-[10px] text-muted-foreground">{matchedArt.artifact_id.slice(0, 12)}</span>
          )}
        </div>
        {imgSrc && (
          <div className="border-b bg-black/40 p-2">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              src={imgSrc}
              alt={matchedArt?.caption ?? `${docId ?? "evidence"} page ${page}`}
              className="max-h-52 w-full rounded object-contain"
            />
          </div>
        )}
        <div className="flex flex-col gap-1.5 px-3 py-2.5 text-xs">
          {docMeta?.title && <p className="truncate font-medium text-foreground">{docMeta.title}</p>}
          {matchedArt?.caption && <p className="line-clamp-3 text-muted-foreground">{matchedArt.caption}</p>}
          {docId && (
            <Link
              href={`/evidence/${encodeURIComponent(docId)}/${page}`}
              className="mt-1 inline-flex w-fit items-center gap-1 text-[11px] font-medium text-primary hover:underline"
            >
              <Eye className="size-3" aria-hidden="true" /> Inspect full page
            </Link>
          )}
        </div>
      </HoverCardContent>
    </HoverCard>
  );
}

/** The model writes the label, so the destination is shown beside it. */
function hostOf(href: string): string {
  try {
    return new URL(href).host;
  } catch {
    return href;
  }
}

const INLINE_RE =
  /(\[\[[^\]]+\]\]|\((?:ART-[A-Z0-9]+|DOC-[A-Z0-9-]+(?:\s*,?\s*p\.?\s*\d+)?)\)|\b(?:ART-[A-Z0-9]{10,}|DOC-[A-Z0-9-]{6,}(?:\s*,?\s*p\.?\s*\d+)?)\b|`[^`]+`|\*\*[^*]+\*\*|\*[^*\n]+\*|\[[^\]]+\]\(https?:\/\/[^)]+\))/g;

function renderInline(
  raw: string,
  artifacts: ChatArtifact[],
  documents: PackageDocument[] | null | undefined,
  onOpenEvidence: ((t: CitationTarget) => void) | undefined,
): ReactNode[] {
  const out: ReactNode[] = [];
  let last = 0;
  let key = 0;
  for (const m of raw.matchAll(INLINE_RE)) {
    const idx = m.index ?? 0;
    if (idx > last) out.push(<Fragment key={`t-${key++}`}>{raw.slice(last, idx)}</Fragment>);
    const tok = m[0];
    if (tok.startsWith("[[") && tok.endsWith("]]")) {
      // one chip per id; the comma in "DOC-X, p.3" does not split
      for (const part of tok.slice(2, -2).trim().split(/\s*[,;]\s*(?=(?:ART|DOC)-)/)) {
        out.push(
          <CitationChip
            key={`c-${key++}`}
            token={part}
            artifacts={artifacts}
            documents={documents}
            onOpenEvidence={onOpenEvidence}
          />,
        );
      }
    } else if (
      (tok.startsWith("(") && tok.endsWith(")") && /\b(?:ART-|DOC-)/.test(tok)) ||
      /^(?:ART-[A-Z0-9]{10,}|DOC-[A-Z0-9-]{6,})/.test(tok)
    ) {
      out.push(
        <CitationChip
          key={`c-${key++}`}
          token={tok.replace(/^\(|\)$/g, "")}
          artifacts={artifacts}
          documents={documents}
          onOpenEvidence={onOpenEvidence}
        />,
      );
    } else if (tok.startsWith("`") && tok.endsWith("`")) {
      out.push(
        <code key={`k-${key++}`} className="rounded bg-muted px-1.5 py-0.5 font-mono text-[12px] text-foreground">
          {tok.slice(1, -1)}
        </code>,
      );
    } else if (tok.startsWith("**") && tok.endsWith("**")) {
      out.push(
        <strong key={`b-${key++}`} className="font-semibold text-foreground">
          {renderInline(tok.slice(2, -2), artifacts, documents, onOpenEvidence)}
        </strong>,
      );
    } else if (tok.startsWith("*") && tok.endsWith("*")) {
      out.push(
        <em key={`i-${key++}`} className="italic text-foreground/90">
          {tok.slice(1, -1)}
        </em>,
      );
    } else if (tok.startsWith("[")) {
      const lm = tok.match(/^\[([^\]]+)\]\((https?:\/\/[^)]+)\)$/);
      if (lm) {
        out.push(
          <a
            key={`a-${key++}`}
            href={lm[2]}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-0.5 text-primary underline underline-offset-2 hover:text-primary/80"
          >
            {lm[1]}
            <span className="text-[11px] text-muted-foreground">({hostOf(lm[2]!)})</span>
            <ExternalLink className="size-3" aria-hidden="true" />
          </a>,
        );
      } else {
        out.push(<Fragment key={`t-${key++}`}>{tok}</Fragment>);
      }
    }
    last = idx + tok.length;
  }
  if (last < raw.length) out.push(<Fragment key={`t-${key++}`}>{raw.slice(last)}</Fragment>);
  return out;
}

function splitTableRow(line: string): string[] {
  const trimmed = line.trim().replace(/^\|/, "").replace(/\|$/, "");
  return trimmed.split("|").map((c) => c.trim());
}

function isTableSep(line: string): boolean {
  const t = line.trim();
  return t.includes("|") && /^\|?[\s:|-]+\|[\s:|-]*$/.test(t);
}

export function MarkdownMessage({ text, streaming, artifacts = [], documents, onOpenEvidence }: MarkdownMessageProps) {
  const lines = text.replace(/\r\n/g, "\n").split("\n");
  const blocks: ReactNode[] = [];
  let i = 0;
  let bk = 0;

  while (i < lines.length) {
    const line = lines[i] ?? "";
    const trimmed = line.trim();

    if (!trimmed) {
      i++;
      continue;
    }

    if (trimmed.startsWith("```")) {
      const codeLines: string[] = [];
      i++;
      while (i < lines.length && !(lines[i] ?? "").trim().startsWith("```")) {
        codeLines.push(lines[i] ?? "");
        i++;
      }
      i++;
      blocks.push(
        <pre key={`code-${bk++}`} className="my-2 overflow-x-auto rounded-lg border bg-muted/40 p-3 font-mono text-xs leading-relaxed text-foreground">
          <code>{codeLines.join("\n")}</code>
        </pre>,
      );
      continue;
    }

    if (/^---+$/.test(trimmed) || /^\*\*\*+$/.test(trimmed)) {
      blocks.push(<hr key={`hr-${bk++}`} className="my-3 border-border/60" />);
      i++;
      continue;
    }

    const heading = trimmed.match(/^(#{1,4})\s+(.+)$/);
    if (heading) {
      const level = heading[1]!.length;
      const body = renderInline(heading[2]!, artifacts, documents, onOpenEvidence);
      const cls =
        level === 1
          ? "mt-4 mb-1.5 text-lg font-semibold tracking-tight text-foreground"
          : level === 2
            ? "mt-3.5 mb-1.5 text-base font-semibold tracking-tight text-foreground"
            : "mt-3 mb-1 text-sm font-semibold text-foreground";
      blocks.push(
        <div key={`h-${bk++}`} className={cls}>
          {body}
        </div>,
      );
      i++;
      continue;
    }

    // GFM Table
    if (trimmed.includes("|") && i + 1 < lines.length && isTableSep(lines[i + 1] ?? "")) {
      const headers = splitTableRow(line);
      i += 2;
      const rows: string[][] = [];
      while (i < lines.length && (lines[i] ?? "").trim().includes("|")) {
        rows.push(splitTableRow(lines[i]!));
        i++;
      }
      blocks.push(
        <div key={`tbl-${bk++}`} className="my-3 overflow-x-auto rounded-xl border border-border/80 bg-card/60">
          <Table>
            <TableHeader className="bg-muted/40">
              <TableRow>
                {headers.map((h, ci) => (
                  <TableHead key={ci} className="whitespace-nowrap px-3 py-2 text-xs font-semibold text-foreground">
                    {renderInline(h, artifacts, documents, onOpenEvidence)}
                  </TableHead>
                ))}
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((row, ri) => (
                <TableRow key={ri} className="hover:bg-muted/25">
                  {headers.map((_, ci) => (
                    <TableCell key={ci} className="px-3 py-2 align-top text-xs leading-relaxed text-foreground/90">
                      {renderInline(row[ci] ?? "", artifacts, documents, onOpenEvidence)}
                    </TableCell>
                  ))}
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>,
      );
      continue;
    }

    // Bullet list
    if (/^\s*[-*•]\s+/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*[-*•]\s+/.test(lines[i] ?? "")) {
        items.push((lines[i] ?? "").replace(/^\s*[-*•]\s+/, ""));
        i++;
      }
      blocks.push(
        <ul key={`ul-${bk++}`} className="my-2 list-disc space-y-1.5 pl-5 text-sm leading-relaxed text-foreground/90">
          {items.map((it, idx) => (
            <li key={idx}>{renderInline(it, artifacts, documents, onOpenEvidence)}</li>
          ))}
        </ul>,
      );
      continue;
    }

    // Ordered list
    if (/^\s*\d+\.\s+/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i] ?? "")) {
        items.push((lines[i] ?? "").replace(/^\s*\d+\.\s+/, ""));
        i++;
      }
      blocks.push(
        <ol key={`ol-${bk++}`} className="my-2 list-decimal space-y-1.5 pl-5 text-sm leading-relaxed text-foreground/90">
          {items.map((it, idx) => (
            <li key={idx}>{renderInline(it, artifacts, documents, onOpenEvidence)}</li>
          ))}
        </ol>,
      );
      continue;
    }

    // Blockquote
    if (trimmed.startsWith(">")) {
      const qlines: string[] = [];
      while (i < lines.length && (lines[i] ?? "").trim().startsWith(">")) {
        qlines.push((lines[i] ?? "").trim().replace(/^>\s?/, ""));
        i++;
      }
      blocks.push(
        <blockquote key={`bq-${bk++}`} className="my-2 border-l-2 border-primary/60 pl-3 text-sm italic text-muted-foreground">
          {renderInline(qlines.join(" "), artifacts, documents, onOpenEvidence)}
        </blockquote>,
      );
      continue;
    }

    // Paragraph (collect consecutive plain lines)
    const para: string[] = [];
    while (i < lines.length) {
      const cur = lines[i] ?? "";
      const ct = cur.trim();
      // The first line is always taken: no branch above claimed it, so skipping it would loop forever.
      if (
        para.length > 0 &&
        (!ct ||
        /^#{1,4}\s+\S/.test(ct) ||
        ct.startsWith("```") ||
        ct.startsWith(">") ||
        /^---+$/.test(ct) ||
        /^\s*[-*•]\s+/.test(cur) ||
        /^\s*\d+\.\s+/.test(cur) ||
        (ct.includes("|") && i + 1 < lines.length && isTableSep(lines[i + 1] ?? "")))
      ) {
        break;
      }
      para.push(ct);
      i++;
    }
    blocks.push(
      <p key={`p-${bk++}`} className="my-1.5 text-sm leading-relaxed text-foreground/90">
        {renderInline(para.join(" "), artifacts, documents, onOpenEvidence)}
      </p>,
    );
  }

  return (
    <div className="amber-md space-y-1">
      {blocks}
      {streaming && <span className="ml-1 inline-block h-3.5 w-1.5 animate-pulse bg-primary align-middle" aria-hidden="true" />}
    </div>
  );
}
