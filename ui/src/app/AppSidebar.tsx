"use client";
/**
 * The console's left sidebar, shaped like an AI chat app: a new-request button, the threads kept on
 * this desk, then the few places a handler goes besides the chat. Collapses to icons (cmd+B).
 */
import {
  BookOpenCheck,
  ClipboardList,
  GitCompareArrows,
  Hand,
  History,
  MessageSquare,
  Network,
  Radar,
  ShieldCheck,
  SquarePen,
} from "lucide-react";
import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import {
  Sidebar,
  SidebarContent,
  SidebarFooter,
  SidebarGroup,
  SidebarGroupContent,
  SidebarGroupLabel,
  SidebarHeader,
  SidebarMenu,
  SidebarMenuBadge,
  SidebarMenuButton,
  SidebarMenuItem,
  SidebarRail,
} from "@/components/ui/sidebar";
import { chatOf, chatsOf, useThreads } from "@/lib/threads";
import { useOpenCount } from "./useOpenCount";

const PLACES = [
  { href: "/needs-you", label: "Needs you", Icon: Hand, tally: true },
  { href: "/packages", label: "Packages", Icon: ClipboardList },
  { href: "/scorecard", label: "Scorecard", Icon: BookOpenCheck },
  { href: "/audit", label: "Audit", Icon: ShieldCheck },
] as const;

const MORE = [
  { href: "/mission", label: "All runs", Icon: Radar },
  { href: "/changes", label: "What changed", Icon: History },
  { href: "/compare", label: "Compare runs", Icon: GitCompareArrows },
  { href: "/deployment", label: "Profile and egress", Icon: Network },
] as const;

export function AppSidebar() {
  const path = usePathname() ?? "/";
  const params = useSearchParams();
  const current = params?.get("t") ?? null;
  const threads = useThreads((s) => s.threads);
  const open = useOpenCount();
  const recent = chatsOf(threads).slice(0, 12);
  // an old link may name a later turn: it still lights its conversation
  const turn = threads.find((t) => t.id === current);
  const currentChat = turn ? chatOf(turn) : current;
  return (
    <Sidebar collapsible="icon" aria-label="Console">
      <SidebarHeader>
        <div className="flex h-8 items-center gap-2 px-1.5 group-data-[collapsible=icon]:px-0">
          <span aria-hidden="true" className="grid size-6 shrink-0 place-items-center rounded-md bg-primary text-xs font-bold text-primary-foreground">A</span>
          <span className="truncate text-sm font-semibold group-data-[collapsible=icon]:hidden">Amber</span>
        </div>
        <SidebarMenu>
          <SidebarMenuItem>
            <SidebarMenuButton asChild tooltip="New request" isActive={path === "/" && !current && !params?.get("run")}>
              <Link href="/"><SquarePen aria-hidden="true" /> <span>New request</span></Link>
            </SidebarMenuButton>
          </SidebarMenuItem>
        </SidebarMenu>
      </SidebarHeader>
      <SidebarContent>
        <SidebarGroup>
          <SidebarGroupContent>
            <SidebarMenu>
              {PLACES.map((v) => (
                <SidebarMenuItem key={v.href}>
                  <SidebarMenuButton asChild tooltip={v.label} isActive={path.startsWith(v.href)}>
                    <Link href={v.href}><v.Icon aria-hidden="true" /> <span>{v.label}</span></Link>
                  </SidebarMenuButton>
                  {"tally" in v && open > 0 && (
                    <SidebarMenuBadge className="bg-warn-soft text-warn" aria-label={`${open} waiting`}>{open}</SidebarMenuBadge>
                  )}
                </SidebarMenuItem>
              ))}
            </SidebarMenu>
          </SidebarGroupContent>
        </SidebarGroup>
        <SidebarGroup className="group-data-[collapsible=icon]:hidden">
          <SidebarGroupLabel>Threads</SidebarGroupLabel>
          <SidebarGroupContent>
            <SidebarMenu>
              {recent.length === 0 && <p className="px-2 py-1 text-xs text-muted-foreground">Requests you send appear here.</p>}
              {recent.map(({ id, turns }) => (
                <SidebarMenuItem key={id}>
                  <SidebarMenuButton asChild isActive={currentChat === id} title={turns[0]!.prompt}>
                    <Link href={`/?t=${id}`}><MessageSquare aria-hidden="true" /> <span>{turns[0]!.prompt}</span></Link>
                  </SidebarMenuButton>
                </SidebarMenuItem>
              ))}
            </SidebarMenu>
          </SidebarGroupContent>
        </SidebarGroup>
        <SidebarGroup className="mt-auto">
          <SidebarGroupLabel>More</SidebarGroupLabel>
          <SidebarGroupContent>
            <SidebarMenu>
              {MORE.map((v) => (
                <SidebarMenuItem key={v.href}>
                  <SidebarMenuButton asChild size="sm" tooltip={v.label}
                    isActive={v.href === "/mission" ? path.startsWith("/mission") || path.startsWith("/runs") || path.startsWith("/evidence") : path.startsWith(v.href)}>
                    <Link href={v.href}><v.Icon aria-hidden="true" /> <span>{v.label}</span></Link>
                  </SidebarMenuButton>
                </SidebarMenuItem>
              ))}
            </SidebarMenu>
          </SidebarGroupContent>
        </SidebarGroup>
      </SidebarContent>
      <SidebarFooter className="group-data-[collapsible=icon]:hidden">
        <p className="px-2 text-xs text-muted-foreground"><kbd className="font-mono">⌘K</kbd> to jump anywhere</p>
      </SidebarFooter>
      <SidebarRail />
    </Sidebar>
  );
}
