import type { ComponentChildren } from "preact";
import { useCallback, useEffect, useState } from "preact/hooks";
import { t, tFor } from "../strings";
import { Aside, Button, Card, CardHead } from "../ui";
import type { Side } from "../panes/types";
import { DockTitle, type DockHead } from "./dockTitle";
import { clampedPlace, openedPlace, readDock, writeDock, type CardPlace, type DockState } from "./asideDock";

export const FLOAT_WIDTH = 320;
const BAR_HEIGHT = 40;

export interface AsideDockProps {
  side: Side;
  ids: string[];
  render: (id: string) => ComponentChildren;
}

function viewSize(): { width: number; height: number } {
  return { width: globalThis.innerWidth || 1280, height: globalThis.innerHeight || 800 };
}

function capturePointer(bar: HTMLElement, pointer: number): boolean {
  try {
    bar.setPointerCapture?.(pointer);
    return true;
  } catch {
    return false;
  }
}

interface DockCardProps {
  label: string;
  place: CardPlace;
  floating: boolean;
  slot: number;
  onChange: (place: CardPlace) => void;
  onNamed: (title: string) => void;
  children: ComponentChildren;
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
  const aside = edgesOf(".aside:not(.aside-tab)");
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

function DockCard({ label, place, floating, slot, onChange, onNamed, children }: DockCardProps) {
  const collapsed = place.collapsed === true;
  const [named, setNamed] = useState<DockHead | null>(null);
  const name = useCallback((head: DockHead) => setNamed(head), []);
  const shownLabel = named?.title ?? label;
  useEffect(() => onNamed(shownLabel), [onNamed, shownLabel]);

  const startDrag = (event: PointerEvent) => {
    if (!floating || event.button !== 0) return;
    const target = event.target as Element | null;
    if (!target?.closest?.(".card-head") || target.closest("button")) return;
    const card = event.currentTarget as HTMLElement;
    const bar = card.querySelector(".card-head") as HTMLElement | null;
    if (!bar) return;
    const box = card.getBoundingClientRect();
    const barBox = bar.getBoundingClientRect();
    const offsetX = event.clientX - box.left;
    const offsetY = event.clientY - box.top;
    let last: { x: number; y: number } | undefined;
    const move = (moved: PointerEvent) => {
      const size = viewSize();
      last = clampedPlace(moved.clientX - offsetX, moved.clientY - offsetY, box.width || FLOAT_WIDTH, barBox.height || BAR_HEIGHT, size.width, size.height);
      card.style.left = `${last.x}px`;
      card.style.top = `${last.y}px`;
      card.style.bottom = "";
    };
    const done = () => {
      card.removeEventListener("pointermove", move);
      card.removeEventListener("pointerup", done);
      card.removeEventListener("pointercancel", done);
      card.classList.remove("is-dragging");
      if (last) onChange({ ...place, x: last.x, y: last.y });
    };
    capturePointer(card, event.pointerId);
    card.classList.add("is-dragging");
    card.addEventListener("pointermove", move);
    card.addEventListener("pointerup", done);
    card.addEventListener("pointercancel", done);
    event.preventDefault();
  };

  const undock = () => onChange({ collapsed: place.collapsed, floating: true });
  const foldLabel = t(collapsed ? "aside.expand" : "aside.collapse", { name: shownLabel });
  const floatLabel = t(floating ? "aside.dock" : "aside.undock", { name: shownLabel });

  return (
    <section class={`dock-card${collapsed ? " is-collapsed" : ""}${floating ? " is-floating" : ""}`} aria-label={shownLabel}
      style={floating ? floatStyle(place, slot) : undefined} onPointerDown={startDrag} title={floating ? t("aside.drag") : undefined}>
      <Card>
        <CardHead title={shownLabel} meta={named?.meta} actions={<>
          <Button small icon={collapsed ? "chevronDown" : "chevronUp"} label={foldLabel} title={foldLabel} expanded={!collapsed}
            onClick={() => onChange({ ...place, collapsed: !collapsed })} />
          <Button small icon={floating ? "popIn" : "popOut"} label={floatLabel} title={floatLabel}
            onClick={floating ? () => onChange({ ...place, floating: false }) : undock} />
        </>} />
        <div class="dock-body" hidden={collapsed}><DockTitle.Provider value={name}>{children}</DockTitle.Provider></div>
      </Card>
    </section>
  );
}

export const FOLDED_FIRST = ["brief"];

export function AsideDock({ side, ids, render }: AsideDockProps) {
  const [state, setState] = useState<DockState>(() => readDock(side));
  const [names, setNames] = useState<Record<string, string>>({});
  const [namers] = useState(() => new Map<string, (title: string) => void>());
  const namedFor = (id: string) => {
    const held = namers.get(id);
    if (held) return held;
    const made = (title: string) => setNames((was) => (was[id] === title ? was : { ...was, [id]: title }));
    namers.set(id, made);
    return made;
  };
  const update = (next: DockState) => {
    setState(next);
    writeDock(side, next);
  };
  const placeOf = (id: string): CardPlace => state.cards[id] ?? (FOLDED_FIRST.includes(id) ? { collapsed: true } : {});
  const setPlace = (id: string) => (place: CardPlace) => update({ ...state, cards: { ...state.cards, [id]: place } });
  const floats = (id: string) => placeOf(id).floating === true;
  const card = (id: string, slot: number) => (
    <DockCard key={id} label={tFor("pane", id)} place={placeOf(id)} floating={floats(id)} slot={slot} onChange={setPlace(id)} onNamed={namedFor(id)}>
      {render(id)}
    </DockCard>
  );
  const docked = ids.filter((id) => !floats(id));
  const floating = ids.filter(floats);
  const narrow = docked.every((id) => placeOf(id).collapsed === true);
  const hideLabel = t("aside.hide");
  const showLabel = t("aside.show");

  return (
    <>
      {state.hidden ? (
        <aside class="aside aside-tab">
          <Button small icon="chevronsLeft" label={showLabel} title={showLabel} expanded={false} onClick={() => update({ ...state, hidden: false })} />
        </aside>
      ) : (
        <Aside narrow={narrow} head={
          <div class="aside-tools">
            <Button small icon="chevrons" label={hideLabel} title={hideLabel} expanded={true} onClick={() => update({ ...state, hidden: true })} />
          </div>
        }>
          {narrow
            ? docked.map((id) => {
              const title = names[id] ?? tFor("pane", id);
              const expand = t("aside.expand", { name: title });
              return <Button key={id} small label={expand} title={expand} expanded={false} onClick={() => setPlace(id)({ ...placeOf(id), collapsed: false })}>{title}</Button>;
            })
            : docked.map(card)}
        </Aside>
      )}
      {floating.length > 0 && <div class="dock-floats">{floating.map(card)}</div>}
    </>
  );
}
