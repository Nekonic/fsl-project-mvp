import type { ComponentChildren } from "preact";
import { useCallback, useRef, useState } from "preact/hooks";
import { t, tFor } from "../strings";
import { Card, CardHead } from "../ui";
import type { Side } from "../panes/types";
import { DockTitle, type DockHead } from "./dockTitle";
import { clampedPlace, openedPlace, readDock, writeDock, type CardPlace, type DockState } from "./asideDock";

export const FLOAT_WIDTH = 320;
const BAR_HEIGHT = 40;
export const DRAG_START_PX = 4;

export interface AsideDockProps {
  side: Side;
  ids: string[];
  heights?: Partial<Record<string, number>>;
  render: (id: string) => ComponentChildren;
}

function viewSize(): { width: number; height: number } {
  return { width: globalThis.innerWidth || 1280, height: globalThis.innerHeight || 800 };
}

function capturePointer(handle: HTMLElement, pointer: number): void {
  try {
    handle.setPointerCapture?.(pointer);
  } catch {
    return;
  }
}

function edgesOf(selector: string): { left: number; right: number } | undefined {
  try {
    const box = globalThis.document?.querySelector(selector)?.getBoundingClientRect();
    if (box && box.right > box.left) return { left: box.left, right: box.right };
  } catch {
    return undefined;
  }
  return undefined;
}

export function floatEdges(width: number): { left: number; right: number } {
  const aside = edgesOf(".aside");
  if (aside && aside.right - aside.left >= FLOAT_WIDTH) return aside;
  return edgesOf(".console-main") ?? { left: 0, right: width };
}

function floatStyle(place: CardPlace, slot: number): Record<string, string> {
  const view = viewSize();
  if (place.x !== undefined && place.y !== undefined) {
    const at = clampedPlace(place.x, place.y, FLOAT_WIDTH, BAR_HEIGHT, view.width, view.height);
    return { left: `${at.x}px`, top: `${at.y}px`, width: `${FLOAT_WIDTH}px` };
  }
  const opened = openedPlace(floatEdges(view.width), slot, FLOAT_WIDTH);
  return { left: `${opened.x}px`, bottom: `${opened.bottom}px`, width: `${FLOAT_WIDTH}px` };
}

export function insideBox(box: { left: number; right: number; top: number; bottom: number } | null | undefined, x: number, y: number): boolean {
  return Boolean(box && box.right > box.left && x >= box.left && x <= box.right && y >= box.top && y <= box.bottom);
}

interface DockCardProps {
  label: string;
  place: CardPlace;
  floating: boolean;
  slot: number;
  height?: number;
  overColumn: (x: number, y: number) => boolean;
  onDragging: (over: boolean | null) => void;
  onChange: (place: CardPlace) => void;
  children: ComponentChildren;
}

function clearDragStyle(card: HTMLElement): void {
  card.classList.remove("is-dragging");
  for (const name of ["position", "left", "top", "bottom", "width", "z-index"]) card.style.removeProperty(name);
}

function DockCard({ label, place, floating, slot, height, overColumn, onDragging, onChange, children }: DockCardProps) {
  const collapsed = place.collapsed === true;
  const [named, setNamed] = useState<DockHead | null>(null);
  const name = useCallback((head: DockHead) => setNamed(head), []);
  const shownLabel = named?.title ?? label;
  const fold = () => onChange({ ...place, collapsed: !collapsed });

  const startDrag = (event: PointerEvent) => {
    if (event.button !== 0) return;
    const handle = event.currentTarget as HTMLElement;
    const card = handle.closest(".dock-card") as HTMLElement | null;
    if (!card) return;
    const box = card.getBoundingClientRect();
    const width = box.width || FLOAT_WIDTH;
    const offsetX = event.clientX - box.left;
    const offsetY = event.clientY - box.top;
    const startX = event.clientX;
    const startY = event.clientY;
    let moved = false;
    let last = { x: box.left, y: box.top };
    let over = !floating;
    const move = (step: PointerEvent) => {
      if (!moved && Math.hypot(step.clientX - startX, step.clientY - startY) < DRAG_START_PX) return;
      if (!moved) {
        moved = true;
        card.classList.add("is-dragging");
        card.style.position = "fixed";
        card.style.zIndex = "70";
        card.style.width = `${floating ? FLOAT_WIDTH : width}px`;
      }
      const size = viewSize();
      last = clampedPlace(step.clientX - offsetX, step.clientY - offsetY, floating ? FLOAT_WIDTH : width, BAR_HEIGHT, size.width, size.height);
      card.style.left = `${last.x}px`;
      card.style.top = `${last.y}px`;
      card.style.bottom = "";
      over = overColumn(step.clientX, step.clientY);
      onDragging(over);
    };
    const done = () => {
      handle.removeEventListener("pointermove", move);
      handle.removeEventListener("pointerup", done);
      handle.removeEventListener("pointercancel", done);
      if (!moved) {
        fold();
        return;
      }
      clearDragStyle(card);
      onDragging(null);
      if (over) onChange({ collapsed: place.collapsed });
      else onChange({ collapsed: place.collapsed, floating: true, x: last.x, y: last.y });
    };
    capturePointer(handle, event.pointerId);
    handle.addEventListener("pointermove", move);
    handle.addEventListener("pointerup", done);
    handle.addEventListener("pointercancel", done);
    event.preventDefault();
  };

  const keyed = (event: KeyboardEvent) => {
    if (event.key !== "Enter" && event.key !== " ") return;
    event.preventDefault();
    fold();
  };

  return (
    <section class={`dock-card${collapsed ? " is-collapsed" : ""}${floating ? " is-floating" : ""}`} aria-label={shownLabel}
      hidden={named?.empty === true} style={floating ? floatStyle(place, slot) : undefined}>
      <Card>
        <div class="dock-handle" role="button" tabIndex={0} aria-expanded={!collapsed}
          aria-label={t(collapsed ? "aside.expand" : "aside.collapse", { name: shownLabel })}
          onPointerDown={startDrag} onKeyDown={keyed}>
          <CardHead title={shownLabel} meta={named?.meta} />
        </div>
        <div class={height === undefined ? "dock-body" : "dock-body is-sized"} hidden={collapsed} style={height === undefined ? undefined : { height: `${height}px` }}><DockTitle.Provider value={name}>{children}</DockTitle.Provider></div>
      </Card>
    </section>
  );
}

export const FOLDED_FIRST = ["brief"];

export function AsideDock({ side, ids, heights = {}, render }: AsideDockProps) {
  const [state, setState] = useState<DockState>(() => readDock(side));
  const [dragOver, setDragOver] = useState<boolean | null>(null);
  const column = useRef<HTMLElement>(null);
  const update = (next: DockState) => {
    setState(next);
    writeDock(side, next);
  };
  const placeOf = (id: string): CardPlace => state.cards[id] ?? (FOLDED_FIRST.includes(id) ? { collapsed: true } : {});
  const setPlace = (id: string) => (place: CardPlace) => update({ ...state, hidden: false, cards: { ...state.cards, [id]: place } });
  const floats = (id: string) => placeOf(id).floating === true;
  const overColumn = (x: number, y: number) => insideBox(column.current?.getBoundingClientRect(), x, y);
  const card = (id: string, slot: number) => (
    <DockCard key={id} label={tFor("pane", id)} place={placeOf(id)} floating={floats(id)} slot={slot} height={heights[id]} overColumn={overColumn}
      onDragging={setDragOver} onChange={setPlace(id)}>
      {render(id)}
    </DockCard>
  );
  const docked = ids.filter((id) => !floats(id));
  const floating = ids.filter(floats);
  const showColumn = docked.length > 0 || dragOver !== null;
  const columnClass = ["aside", docked.length ? "" : "aside-drop", dragOver ? "is-drop-target" : ""].filter(Boolean).join(" ");

  return (
    <>
      {showColumn && (
        <aside ref={column} class={columnClass}>
          <div class="aside-body">{docked.map(card)}</div>
        </aside>
      )}
      {floating.length > 0 && <div class="dock-floats">{floating.map(card)}</div>}
    </>
  );
}
