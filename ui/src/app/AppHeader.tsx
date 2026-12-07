"use client";
/** The thin bar above every page: the sidebar toggle, what needs the handler, the active profile. */
import { Hand, Search } from "lucide-react";
import Link from "next/link";
import { Separator } from "@/components/ui/separator";
import { SidebarTrigger } from "@/components/ui/sidebar";
import { useProfile } from "@/lib/api";
import { useOpenCount } from "./useOpenCount";

export function AppHeader() {
  const open = useOpenCount();
  const profile = useProfile();
  return (
    <header className="sticky top-0 z-20 flex h-12 shrink-0 items-center gap-2 border-b bg-background/95 px-3 backdrop-blur-sm">
      <SidebarTrigger aria-label="Toggle sidebar" />
      <Separator orientation="vertical" className="mx-1 h-4" />
      <button
        type="button"
        onClick={() => window.dispatchEvent(new KeyboardEvent("keydown", { key: "k", metaKey: true }))}
        className="hidden h-8 items-center gap-2 rounded-md border px-2.5 text-sm text-muted-foreground hover:bg-accent sm:flex"
      >
        <Search className="size-4" aria-hidden="true" /> Jump to a run, view or package
        <kbd className="ml-6 font-mono text-xs">⌘K</kbd>
      </button>
      <div className="ml-auto flex items-center gap-2">
        <Link
          href="/needs-you"
          className="inline-flex h-8 items-center gap-1.5 rounded-md px-2.5 text-sm hover:bg-accent data-[open=true]:text-warn"
          data-open={open > 0}
          aria-label={open > 0 ? `${open} item${open === 1 ? "" : "s"} need you` : "Nothing needs you"}
        >
          <Hand className="size-4" aria-hidden="true" />
          <span className="tabular-nums">{open}</span>
          <span className="hidden sm:inline">{open === 1 ? "needs you" : "need you"}</span>
        </Link>
        <span className="hidden text-xs text-muted-foreground md:inline" title="Active deployment profile">
          {profile.data ? `${profile.data.id} profile` : profile.isError ? "profile not read" : ""}
        </span>
      </div>
    </header>
  );
}
