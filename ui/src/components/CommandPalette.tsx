"use client";
/** Keyboard command palette (shadcn Command over cmdk): jump to any view, recent run or control. */
import { useState } from "react";
import {
  CommandDialog,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
  CommandShortcut,
} from "@/components/ui/command";

export interface PaletteItem {
  id: string;
  label: string;
  group: string;
  hint?: string;
  keywords?: string[];
  onRun: () => void;
}

export interface CommandPaletteProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  items: PaletteItem[];
  /** Free text that looks like an id gets its own action (e.g. open run RUN-…). */
  onFreeText?: (text: string) => PaletteItem | null;
}

export function CommandPalette({ open, onOpenChange, items, onFreeText }: CommandPaletteProps) {
  const groups = [...new Set(items.map((i) => i.group))];
  return (
    <CommandDialog open={open} onOpenChange={onOpenChange} title="Command palette" description="Go to a view, a run, or type a run id">
      <PaletteBody items={items} groups={groups} onFreeText={onFreeText} close={() => onOpenChange(false)} />
    </CommandDialog>
  );
}

function PaletteBody({
  items,
  groups,
  onFreeText,
  close,
}: {
  items: PaletteItem[];
  groups: string[];
  onFreeText?: (text: string) => PaletteItem | null;
  close: () => void;
}) {
  const [search, setSearch] = useState("");
  const free = search.trim() && onFreeText ? onFreeText(search.trim()) : null;
  return (
    <>
      <CommandInput
        placeholder="Go to a view, a run, or type a run id…"
        value={search}
        onValueChange={setSearch}
      />
      <CommandList>
        <CommandEmpty>No match.</CommandEmpty>
        {free && (
          <CommandGroup heading="Open">
            <CommandItem
              value={`${free.label} ${search}`}
              onSelect={() => {
                free.onRun();
                close();
              }}
            >
              {free.label}
            </CommandItem>
          </CommandGroup>
        )}
        {groups.map((g) => (
          <CommandGroup key={g} heading={g}>
            {items
              .filter((i) => i.group === g)
              .map((i) => (
                <CommandItem
                  key={i.id}
                  value={`${i.label} ${i.id}`}
                  keywords={i.keywords}
                  onSelect={() => {
                    i.onRun();
                    close();
                  }}
                >
                  <span>{i.label}</span>
                  {i.hint && <CommandShortcut className="font-mono tracking-normal">{i.hint}</CommandShortcut>}
                </CommandItem>
              ))}
          </CommandGroup>
        ))}
      </CommandList>
    </>
  );
}
