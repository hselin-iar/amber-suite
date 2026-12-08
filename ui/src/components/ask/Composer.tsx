"use client";
/**
 * The request box (AI Elements PromptInput). Attachments are references to documents the API
 * holds, picked from a menu; picked, dropped and pasted files are uploaded first. Under the
 * box, the route the console's stand-in router picked is shown and can be changed before sending.
 * Display and local UI state only; the page owns routing, the request and the call.
 */
import { FileText, ImageIcon, Paperclip, Upload } from "lucide-react";
import { useRef } from "react";
import { Attachment, AttachmentInfo, AttachmentPreview, AttachmentRemove, Attachments } from "@/components/ai-elements/attachments";
import {
  PromptInput,
  PromptInputBody,
  PromptInputButton,
  PromptInputFooter,
  PromptInputHeader,
  PromptInputSelect,
  PromptInputSelectContent,
  PromptInputSelectItem,
  PromptInputSelectTrigger,
  PromptInputSelectValue,
  PromptInputSubmit,
  PromptInputTextarea,
  PromptInputTools,
} from "@/components/ai-elements/prompt-input";
import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import type { PackageDocument } from "@/lib/api";
import type { RouteOutcome, Size } from "@/lib/ask-router";
import type { ServedRoute } from "@/lib/served-routes";
import { specialistLabel, specialistPaint, toolShort } from "@/lib/specialists";

export interface ComposerProps {
  value: string;
  onChange: (v: string) => void;
  documents: PackageDocument[] | null;
  /** why there is no document list (route not served, error), when `documents` is null */
  documentsNote: string | null;
  attached: string[];
  onToggleDocument: (id: string) => void;
  routes: ServedRoute[] | null;
  routesNote: string | null;
  /** the stand-in's pick for the current words (null while there are none) */
  outcome: RouteOutcome | null;
  /** the route and size that will be sent (the pick, or the handler's override) */
  route: ServedRoute | null;
  size: Size;
  overridden: boolean;
  onRoute: (path: string | null) => void;
  onSize: (s: Size) => void;
  onSend: () => void;
  /** set while this conversation is being answered: the send button becomes a stop button */
  onStop?: () => void;
  sending: boolean;
  /** what blocks sending, said in words; null when it can be sent */
  blocked: string | null;
  compact?: boolean;
  /** When present, allows uploading PDF or image files (`PNG`, `JPEG`, `WEBP`). */
  onUploadFiles?: (files: FileList | File[]) => void;
  uploading?: boolean;
  liveChat?: boolean;
}

export function routeTitle(r: ServedRoute): string {
  return r.kind === "suite" ? `Full plan: ${toolShort(r.name).replace(/_/g, " ")}` : specialistLabel(r.specialist);
}

/** What the menu offers: each plan, and each agent once. The agent picks its own tool. */
export function agentChoices(routes: readonly ServedRoute[]): ServedRoute[] {
  return routes.filter((r, i) => r.kind === "suite" || routes.findIndex((o) => o.specialist === r.specialist) === i);
}

const AUTO = "__auto";
// what the upload route reads; ".xml" and ".xer" are schedule exports
const UPLOAD_ACCEPT = "application/pdf,image/png,image/jpeg,image/webp,image/gif,.xml,.xer";

export function Composer(p: ComposerProps) {
  const fileRef = useRef<HTMLInputElement>(null);
  const docTitle = (id: string) => {
    const doc = p.documents?.find((d) => d.document_id === id);
    if (!doc) return id;
    return doc.doc_type ? `${doc.title} [${doc.doc_type}]` : doc.title;
  };
  const docMedia = (id: string) => p.documents?.find((d) => d.document_id === id)?.media_type ?? "application/pdf";
  return (
    <div className="flex flex-col gap-2">
      <PromptInput
        noFiles={!p.onUploadFiles}
        accept={p.onUploadFiles ? UPLOAD_ACCEPT : undefined}
        aria-label="Ask Amber"
        className="rounded-2xl border-border/80 bg-card/95 p-1.5 shadow-xl shadow-black/20 [&_[data-slot=input-group]]:border-0 [&_[data-slot=input-group]]:bg-transparent [&_[data-slot=input-group]]:shadow-none"
        onFiles={p.onUploadFiles}
        onSubmit={() => {
          if (!p.blocked && !p.sending && !p.uploading) p.onSend();
        }}
      >
        {p.attached.length > 0 && (
          <PromptInputHeader className="px-2 pt-2">
            <Attachments variant="inline" aria-label="Attached documents" role="list">
              {p.attached.map((id) => {
                const mt = docMedia(id);
                const isImg = mt.startsWith("image/");
                return (
                  <Attachment
                    key={id}
                    role="listitem"
                    data={{ id, type: "source-document", sourceId: id, mediaType: mt, title: docTitle(id) }}
                    onRemove={() => p.onToggleDocument(id)}
                  >
                    <AttachmentPreview
                      fallbackIcon={
                        isImg
                          ? <ImageIcon className="size-3 text-muted-foreground" aria-hidden="true" />
                          : <FileText className="size-3 text-muted-foreground" aria-hidden="true" />
                      }
                    />
                    <AttachmentInfo className="max-w-56" />
                    <AttachmentRemove label={`Detach ${id}`} className="opacity-100" />
                  </Attachment>
                );
              })}
            </Attachments>
          </PromptInputHeader>
        )}
        <PromptInputBody>
          <PromptInputTextarea
            id="ask-input"
            aria-label="Ask the specialists"
            className={p.compact ? "min-h-14 px-3 py-2.5 text-[15px] leading-relaxed" : "min-h-28 px-3.5 py-3 text-[15px] leading-relaxed"}
            value={p.value}
            onChange={(e) => p.onChange(e.target.value)}
            placeholder={
              p.liveChat
                ? "Check a spec, quote or schedule…"
                : "Ask about this package, for example: level the bids and flag anything that needs me"
            }
          />
        </PromptInputBody>
        <PromptInputFooter className="px-2 pb-1.5 pt-1">
          <PromptInputTools className="min-w-0 flex-wrap gap-1.5">
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <PromptInputButton disabled={!p.documents} title={p.documentsNote ?? undefined} className="rounded-xl">
                  <Paperclip className="size-4" aria-hidden="true" /> <span className="max-sm:sr-only">{p.liveChat ? "Package files" : "Attach from this package"}</span>
                </PromptInputButton>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="start" className="w-80 rounded-xl" aria-label="Documents in this package">
                <DropdownMenuLabel className="text-xs font-normal text-muted-foreground">
                  {p.liveChat ? "Select pre-loaded package files to include." : "Documents this package already holds. There is no upload; a request can only point at these."}
                </DropdownMenuLabel>
                <DropdownMenuSeparator />
                {(p.documents ?? []).map((d) => (
                  <DropdownMenuCheckboxItem
                    key={d.document_id}
                    checked={p.attached.includes(d.document_id)}
                    onSelect={(e) => e.preventDefault()}
                    onCheckedChange={() => p.onToggleDocument(d.document_id)}
                  >
                    <span className="flex min-w-0 flex-col">
                      <span className="truncate">{d.title}</span>
                      <span className="text-xs text-muted-foreground">
                        <span className="font-mono">{d.document_id}</span>
                        {d.doc_type ? ` · ${d.doc_type}` : ""} · {d.source}{d.original ? " · page images available" : ""}
                      </span>
                    </span>
                  </DropdownMenuCheckboxItem>
                ))}
              </DropdownMenuContent>
            </DropdownMenu>
            {p.onUploadFiles && (
              <>
                <input
                  ref={fileRef}
                  type="file"
                  multiple
                  accept={UPLOAD_ACCEPT}
                  className="hidden"
                  aria-label="Upload file input"
                  onChange={(e) => {
                    if (e.target.files?.length) p.onUploadFiles?.(e.target.files);
                    e.target.value = "";
                  }}
                />
                <PromptInputButton
                  disabled={p.uploading}
                  onClick={() => fileRef.current?.click()}
                  title="Upload a PDF, drawing, nameplate image, or schedule file (.xml, .xer)"
                  className="rounded-xl"
                >
                  <Upload className="size-4" aria-hidden="true" />
                  <span className="max-sm:sr-only">{p.uploading ? "Uploading…" : "Upload"}</span>
                </PromptInputButton>
              </>
            )}
            {p.routes && p.routes.length > 0 && (
              <>
                <PromptInputSelect value={p.overridden && p.route ? p.route.path : AUTO} onValueChange={(v) => p.onRoute(v === AUTO ? null : v)}>
                  <PromptInputSelectTrigger id="ask-route" aria-label="Route" size="sm" className="max-w-72 rounded-xl">
                    <PromptInputSelectValue />
                  </PromptInputSelectTrigger>
                  <PromptInputSelectContent>
                    <PromptInputSelectItem value={AUTO}>
                      {p.liveChat
                        ? "All agents"
                        : p.outcome?.ok
                          ? `Auto: ${routeTitle(p.outcome.choice.route)}`
                          : "Auto"}
                    </PromptInputSelectItem>
                    {agentChoices(p.routes).map((r) => (
                      <PromptInputSelectItem key={r.path} value={r.path}>{routeTitle(r)}</PromptInputSelectItem>
                    ))}
                  </PromptInputSelectContent>
                </PromptInputSelect>
                <PromptInputSelect value={p.size} onValueChange={(v) => p.onSize(v as Size)}>
                  <PromptInputSelectTrigger id="ask-size" aria-label="Size" size="sm" className="rounded-xl" data-value={p.size}>
                    <PromptInputSelectValue />
                  </PromptInputSelectTrigger>
                  <PromptInputSelectContent>
                    <PromptInputSelectItem value="small">Quick</PromptInputSelectItem>
                    <PromptInputSelectItem value="medium">Standard</PromptInputSelectItem>
                    <PromptInputSelectItem value="large">Thorough</PromptInputSelectItem>
                  </PromptInputSelectContent>
                </PromptInputSelect>
              </>
            )}
          </PromptInputTools>
          {p.onStop ? (
            <PromptInputSubmit aria-label="Stop" title="Stop, and put the request back in the box" status="streaming" onStop={p.onStop} />
          ) : (
            <PromptInputSubmit
              aria-label="Send"
              disabled={Boolean(p.blocked) || p.sending || p.uploading}
              status={p.sending ? "submitted" : undefined}
            />
          )}
        </PromptInputFooter>
      </PromptInput>

      {p.liveChat ? (
        p.blocked && p.value.trim() ? (
          <div className="px-2 text-xs text-warn" aria-live="polite">{p.blocked}</div>
        ) : null
      ) : (
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1 px-1 text-xs text-muted-foreground" aria-live="polite">
          {p.route ? (
            <span className="route-pill inline-flex items-center gap-1.5 text-foreground" data-kind={p.route.kind}>
              <span
                aria-hidden="true"
                className="size-2 rounded-full"
                style={{ background: p.route.specialist ? `var(--paint-${specialistPaint(p.route.specialist)})` : "var(--primary)" }}
              />
              {routeTitle(p.route)}
            </span>
          ) : (
            <span>{p.routesNote ?? (p.value.trim() ? "No route picked" : "Amber picks the specialists when you type")}</span>
          )}
          {p.blocked && p.value.trim() ? <strong className="font-medium text-warn">{p.blocked}</strong> : null}
          <span className="basis-full text-muted-foreground/80">
            Routing is a keyword match, not a model. Your words travel only as the request&apos;s label.
          </span>
        </div>
      )}
    </div>
  );
}
