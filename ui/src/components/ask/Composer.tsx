"use client";
/**
 * The request box (AI Elements PromptInput). Attachments are references to documents the API
 * already holds, picked from a menu; nothing is uploaded and dropped files are ignored. Under the
 * box, the route the console's stand-in router picked is shown and can be changed before sending.
 * Display and local UI state only; the page owns routing, the request and the call.
 */
import { FileText, Paperclip } from "lucide-react";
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
  sending: boolean;
  /** what blocks sending, said in words; null when it can be sent */
  blocked: string | null;
  compact?: boolean;
}

export function routeTitle(r: ServedRoute): string {
  return r.kind === "suite" ? `Full plan: ${toolShort(r.name).replace(/_/g, " ")}` : specialistLabel(r.specialist);
}

const AUTO = "__auto";

export function Composer(p: ComposerProps) {
  const docTitle = (id: string) => p.documents?.find((d) => d.document_id === id)?.title ?? id;
  return (
    <div className="flex flex-col gap-2">
      <PromptInput
        noFiles
        aria-label="Ask Amber"
        className="rounded-lg bg-card [&_[data-slot=input-group]]:bg-card"
        onSubmit={() => {
          if (!p.blocked && !p.sending) p.onSend();
        }}
      >
        {p.attached.length > 0 && (
          <PromptInputHeader className="px-2 pt-2">
            <Attachments variant="inline" aria-label="Attached documents" role="list">
              {p.attached.map((id) => (
                <Attachment
                  key={id}
                  role="listitem"
                  data={{ id, type: "source-document", sourceId: id, mediaType: "application/pdf", title: docTitle(id) }}
                  onRemove={() => p.onToggleDocument(id)}
                >
                  <AttachmentPreview fallbackIcon={<FileText className="size-3 text-muted-foreground" aria-hidden="true" />} />
                  <AttachmentInfo className="max-w-56" />
                  <AttachmentRemove label={`Detach ${id}`} className="opacity-100" />
                </Attachment>
              ))}
            </Attachments>
          </PromptInputHeader>
        )}
        <PromptInputBody>
          <PromptInputTextarea
            id="ask-input"
            aria-label="Ask the specialists"
            className={p.compact ? "min-h-12" : "min-h-20"}
            value={p.value}
            onChange={(e) => p.onChange(e.target.value)}
            placeholder="Ask about this package, for example: level the bids and flag anything that needs me"
          />
        </PromptInputBody>
        <PromptInputFooter>
          <PromptInputTools className="min-w-0 flex-wrap">
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <PromptInputButton disabled={!p.documents} title={p.documentsNote ?? undefined}>
                  <Paperclip className="size-4" aria-hidden="true" /> <span className="max-sm:sr-only">Attach from this package</span>
                </PromptInputButton>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="start" className="w-80" aria-label="Documents in this package">
                <DropdownMenuLabel className="text-xs font-normal text-muted-foreground">
                  Documents this package already holds. There is no upload; a request can only point at these.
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
                        <span className="font-mono">{d.document_id}</span> · {d.source}{d.original ? " · page images available" : ""}
                      </span>
                    </span>
                  </DropdownMenuCheckboxItem>
                ))}
              </DropdownMenuContent>
            </DropdownMenu>
            {p.routes && p.routes.length > 0 && (
              <>
                <PromptInputSelect value={p.overridden && p.route ? p.route.path : AUTO} onValueChange={(v) => p.onRoute(v === AUTO ? null : v)}>
                  <PromptInputSelectTrigger id="ask-route" aria-label="Route" size="sm" className="max-w-72">
                    <PromptInputSelectValue />
                  </PromptInputSelectTrigger>
                  <PromptInputSelectContent>
                    <PromptInputSelectItem value={AUTO}>{p.outcome?.ok ? `Auto: ${routeTitle(p.outcome.choice.route)}` : "Auto"}</PromptInputSelectItem>
                    {p.routes.map((r) => (
                      <PromptInputSelectItem key={r.path} value={r.path}>{routeTitle(r)}</PromptInputSelectItem>
                    ))}
                  </PromptInputSelectContent>
                </PromptInputSelect>
                <PromptInputSelect value={p.size} onValueChange={(v) => p.onSize(v as Size)}>
                  <PromptInputSelectTrigger id="ask-size" aria-label="Size" size="sm" data-value={p.size}>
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
          <PromptInputSubmit
            aria-label="Send"
            disabled={Boolean(p.blocked) || p.sending}
            status={p.sending ? "submitted" : undefined}
          />
        </PromptInputFooter>
      </PromptInput>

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
        <span className="basis-full text-muted-foreground/80">Routing is a keyword match, not a model. Your words travel only as the request&apos;s label.</span>
      </div>
    </div>
  );
}
