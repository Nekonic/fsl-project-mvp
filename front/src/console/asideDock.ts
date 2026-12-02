import type { Side } from "../panes/types";

export interface CardPlace {
  collapsed?: boolean;
  floating?: boolean;
  x?: number;
  y?: number;
}

export interface DockState {
  hidden: boolean;
  cards: Record<string, CardPlace>;
}

export const EMPTY_DOCK: DockState = { hidden: false, cards: {} };

export function dockKey(side: Side): string {
  return `cr.console.aside.${side}`;
}

function storage(): Storage | undefined {
  try {
    return globalThis.localStorage;
  } catch {
    return undefined;
  }
}

function placeOf(value: unknown): CardPlace | undefined {
  if (!value || typeof value !== "object") return undefined;
  const held = value as Record<string, unknown>;
  const place: CardPlace = {};
  if (held.collapsed === true) place.collapsed = true;
  if (held.floating === true) place.floating = true;
  if (typeof held.x === "number" && Number.isFinite(held.x)) place.x = held.x;
  if (typeof held.y === "number" && Number.isFinite(held.y)) place.y = held.y;
  return place;
}

export function readDock(side: Side): DockState {
  try {
    const held = JSON.parse(storage()?.getItem(dockKey(side)) ?? "null") as { hidden?: unknown; cards?: unknown } | null;
    if (!held || typeof held !== "object") return EMPTY_DOCK;
    const cards: Record<string, CardPlace> = {};
    if (held.cards && typeof held.cards === "object") {
      for (const [id, value] of Object.entries(held.cards as Record<string, unknown>)) {
        const place = placeOf(value);
        if (place) cards[id] = place;
      }
    }
    return { hidden: held.hidden === true, cards };
  } catch {
    return EMPTY_DOCK;
  }
}

export function writeDock(side: Side, state: DockState): void {
  try {
    storage()?.setItem(dockKey(side), JSON.stringify(state));
  } catch {
    return;
  }
}

export function clampedPlace(x: number, y: number, width: number, height: number, viewWidth: number, viewHeight: number): { x: number; y: number } {
  return {
    x: Math.round(Math.min(Math.max(0, x), Math.max(0, viewWidth - width))),
    y: Math.round(Math.min(Math.max(0, y), Math.max(0, viewHeight - height))),
  };
}

export const FLOAT_MARGIN = 16;

export function openedPlace(main: { left: number; right: number }, slot: number, width: number): { x: number; bottom: number } {
  const step = width + FLOAT_MARGIN;
  const room = Math.max(1, Math.floor((main.right - main.left - FLOAT_MARGIN) / step));
  return {
    x: Math.max(0, Math.round(main.right - FLOAT_MARGIN - width - (slot % room) * step)),
    bottom: FLOAT_MARGIN + Math.floor(slot / room) * 56,
  };
}

export const PHONE_WIDTH = "(max-width: 767px)";

export function phoneWide(): boolean {
  try {
    return globalThis.matchMedia?.(PHONE_WIDTH).matches ?? false;
  } catch {
    return false;
  }
}
