import type { ComponentChildren } from "preact";
import { useEffect, useState } from "preact/hooks";
import { t, tFor } from "../strings";
import { Aside } from "../ui";
import type { Side } from "../panes/types";
import { clampedPlace, phoneWide, PHONE_WIDTH, readDock, writeDock, type CardPlace, type DockState } from "./asideDock";

export const FLOAT_WIDTH = 320;
const BAR_HEIGHT = 40;

export interface AsideDockProps {
  side: Side;
  ids: string[];
  render: (id: string) => ComponentChildren;
}

function usePhoneWide(): boolean {
  const [phone, setPhone] = useState(phoneWide);
  useEffect(() => {
    let query: MediaQueryList | undefined;
    try {
      query = globalThis.matchMedia?.(PHONE_WIDTH);
    } catch {
      query = undefined;
    }
    if (!query?.addEventListener) return undefined;
    const changed = () => setPhone(phoneWide());
    query.addEventListener("change", changed);
    return () => query?.removeEventListener("change", changed);
  }, []);
  return phone;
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
  canFloat: boolean;
  onChange: (place: CardPlace) => void;
  children: ComponentChildren;
}

function DockCard({ label, place, floating, canFloat, onChange, children }: DockCardProps) {
  const collapsed = place.collapsed === true;
  const view = viewSize();
  const at = floating ? clampedPlace(place.x ?? 0, place.y ?? 0, FLOAT_WIDTH, BAR_HEIGHT, view.width, view.height) : undefined;

  const startDrag = (event: PointerEvent) => {
    if (!floating || event.button !== 0) return;
    if ((event.target as Element | null)?.closest?.("button")) return;
    const bar = event.currentTarget as HTMLElement;
    const card = bar.parentElement;
    if (!card) return;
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
    };
    const done = () => {
      bar.removeEventListener("pointermove", move);
      bar.removeEventListener("pointerup", done);
      bar.removeEventListener("pointercancel", done);
      card.classList.remove("is-dragging");
      if (last) onChange({ ...place, x: last.x, y: last.y });
    };
    capturePointer(bar, event.pointerId);
    card.classList.add("is-dragging");
    bar.addEventListener("pointermove", move);
    bar.addEventListener("pointerup", done);
    bar.addEventListener("pointercancel", done);
    event.preventDefault();
  };

  const undock = () => {
    const size = viewSize();
    onChange({ ...place, floating: true, x: place.x ?? size.width - FLOAT_WIDTH - 32, y: place.y ?? 120 });
  };

  return (
    <section class={`dock-card${collapsed ? " is-collapsed" : ""}${floating ? " is-floating" : ""}`} aria-label={label}
      style={at ? { left: `${at.x}px`, top: `${at.y}px`, width: `${FLOAT_WIDTH}px` } : undefined}>
      <div class="dock-bar" onPointerDown={startDrag} title={floating ? t("aside.drag") : undefined}>
        <b class="dock-label">{collapsed && label}</b>
        <button type="button" class="dock-btn" aria-expanded={!collapsed} aria-label={t(collapsed ? "aside.expand" : "aside.collapse", { name: label })}
          onClick={() => onChange({ ...place, collapsed: !collapsed })}>
          {t(collapsed ? "aside.expand_short" : "aside.collapse_short")}
        </button>
        {canFloat && (
          <button type="button" class="dock-btn" aria-label={t(floating ? "aside.dock" : "aside.undock", { name: label })}
            onClick={floating ? () => onChange({ ...place, floating: false }) : undock}>
            {t(floating ? "aside.dock_short" : "aside.undock_short")}
          </button>
        )}
      </div>
      <div class="dock-body" hidden={collapsed}>{children}</div>
    </section>
  );
}

export function AsideDock({ side, ids, render }: AsideDockProps) {
  const [state, setState] = useState<DockState>(() => readDock(side));
  const phone = usePhoneWide();
  const update = (next: DockState) => {
    setState(next);
    writeDock(side, next);
  };
  const placeOf = (id: string): CardPlace => state.cards[id] ?? {};
  const setPlace = (id: string) => (place: CardPlace) => update({ ...state, cards: { ...state.cards, [id]: place } });
  const floats = (id: string) => !phone && placeOf(id).floating === true;
  const card = (id: string) => (
    <DockCard key={id} label={tFor("pane", id)} place={placeOf(id)} floating={floats(id)} canFloat={!phone} onChange={setPlace(id)}>
      {render(id)}
    </DockCard>
  );
  const docked = ids.filter((id) => !floats(id));
  const floating = ids.filter(floats);
  const hidden = state.hidden && !phone;

  return (
    <>
      {hidden ? (
        <aside class="aside aside-tab">
          <button type="button" class="aside-tab-btn" aria-expanded={false} aria-label={t("aside.show")} onClick={() => update({ ...state, hidden: false })}>
            <span>{t("aside.show_short")}</span>
          </button>
        </aside>
      ) : (
        <Aside head={
          <div class="aside-tools">
            <button type="button" class="dock-btn" aria-expanded={true} aria-label={t("aside.hide")} onClick={() => update({ ...state, hidden: true })}>
              {t("aside.hide_short")}
            </button>
          </div>
        }>
          {docked.map(card)}
        </Aside>
      )}
      {floating.length > 0 && <div class="dock-floats">{floating.map(card)}</div>}
    </>
  );
}
