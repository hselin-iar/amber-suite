"use client";
/** Keyboard command palette (cmdk): jump to any view, recent run or control. */
import { Command } from "cmdk";
import { useState } from "react";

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
    <Command.Dialog
      open={open}
      onOpenChange={onOpenChange}
      label="Command palette"
      className="palette"
      overlayClassName="palette-overlay"
      contentClassName="palette-content"
    >
      <PaletteBody items={items} groups={groups} onFreeText={onFreeText} close={() => onOpenChange(false)} />
    </Command.Dialog>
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
      <Command.Input
        className="palette-input"
        placeholder="Go to a view, a run, or type a run id…"
        value={search}
        onValueChange={setSearch}
      />
      <Command.List className="palette-list">
        <Command.Empty>No match.</Command.Empty>
        {free && (
          <Command.Group heading="Open" className="palette-group">
            <Command.Item
              value={`${free.label} ${search}`}
              className="palette-item"
              onSelect={() => {
                free.onRun();
                close();
              }}
            >
              {free.label}
            </Command.Item>
          </Command.Group>
        )}
        {groups.map((g) => (
          <Command.Group key={g} heading={g} className="palette-group">
            {items
              .filter((i) => i.group === g)
              .map((i) => (
                <Command.Item
                  key={i.id}
                  value={`${i.label} ${i.id}`}
                  keywords={i.keywords}
                  className="palette-item"
                  onSelect={() => {
                    i.onRun();
                    close();
                  }}
                >
                  <span>{i.label}</span>
                  {i.hint && <span className="palette-hint mono">{i.hint}</span>}
                </Command.Item>
              ))}
          </Command.Group>
        ))}
      </Command.List>
    </>
  );
}
