import { Fragment, type ComponentChildren } from "preact";
import { Link } from "./Button";
import { cx } from "./classes";
import { Icon, type IconName } from "./Icon";

export type SideMark = "attack" | "defence";

export interface RoundFact {
  label: ComponentChildren;
  value: ComponentChildren;
  mono?: boolean;
  tone?: "danger";
}

export interface RoundBarProps {
  side: SideMark;
  brand: ComponentChildren;
  home: string;
  facts?: RoundFact[];
  actions?: ComponentChildren;
}

export function RoundBar({ side, brand, home, facts = [], actions }: RoundBarProps) {
  return (
    <header class="topnav roundbar" data-side={side}>
      <Link href={home} className="topnav-brand"><Icon name="brand" size={22} /><span>{brand}</span></Link>
      <div class="roundbar-meta">
        {facts.map((fact, index) => (
          <span class="roundbar-fact" data-tone={fact.tone} key={index}>{fact.label && <span>{fact.label}</span>}<b class={fact.mono ? "mono" : undefined}>{fact.value}</b></span>
        ))}
      </div>
      {actions && <div class="roundbar-actions">{actions}</div>}
    </header>
  );
}

export interface RailGroup {
  label: string;
  side: "attack" | "defence";
}

export interface RailItem {
  id: string;
  label: ComponentChildren;
  icon: IconName;
  reserved?: boolean;
  group?: RailGroup;
}

export interface RailProps {
  items: RailItem[];
  value: string;
  onSelect: (id: string) => void;
}

function startsGroup(items: RailItem[], index: number): RailGroup | undefined {
  const group = items[index]?.group;
  return group && group.label !== items[index - 1]?.group?.label ? group : undefined;
}

export function Rail({ items, value, onSelect }: RailProps) {
  return (
    <nav class="rail" role="tablist">
      {items.map((item, index) => {
        const head = startsGroup(items, index);
        return (
          <Fragment key={item.id}>
            {head && index > 0 && <hr class="rail-rule" aria-hidden="true" />}
            {head && <span class={`rail-group is-${head.side}`}>{head.label}</span>}
            <button type="button" role="tab" class={item.reserved ? "rail-btn is-reserved" : "rail-btn"} aria-selected={item.id === value}
              aria-hidden={item.reserved ? "true" : undefined} tabIndex={item.reserved ? -1 : undefined} disabled={item.reserved} onClick={() => onSelect(item.id)}>
              <Icon name={item.icon} />
              <span>{item.label}</span>
            </button>
          </Fragment>
        );
      })}
    </nav>
  );
}

export interface ConsoleLayoutProps {
  rail?: ComponentChildren;
  children: ComponentChildren;
}

export function ConsoleLayout({ rail, children }: ConsoleLayoutProps) {
  return (
    <div class="console">
      {rail}
      <div class="console-main">{children}</div>
    </div>
  );
}

export function KeptPane({ shown, children }: { shown: boolean; children: ComponentChildren }) {
  return (
    <div class={shown ? "pane" : "pane pane-kept"} aria-hidden={shown ? undefined : true} inert={shown ? undefined : true}>
      {children}
    </div>
  );
}

export interface PaneProps {
  title?: ComponentChildren;
  dark?: boolean;
  scroll?: boolean;
  children: ComponentChildren;
}

export function Pane({ title, dark, scroll = true, children }: PaneProps) {
  return (
    <section class={cx("pane", dark && "pane-dark")}>
      {title && <PaneHeader title={title} />}
      {scroll ? <div class="pane-scroll">{children}</div> : children}
    </section>
  );
}

export function PaneHeader({ title }: { title: ComponentChildren }) {
  return (
    <div class="pane-bar">
      <b class="pane-title">{title}</b>
    </div>
  );
}

export interface PaneSectionProps {
  title?: ComponentChildren;
  children?: ComponentChildren;
}

export function PaneSection({ title, children }: PaneSectionProps) {
  return (
    <section class="pane-section">
      {title && (
        <div class="pane-section-head">
          <h2>{title}</h2>
        </div>
      )}
      {children}
    </section>
  );
}

export function AsideCard({ children }: { children?: ComponentChildren }) {
  return <div class="aside-card">{children}</div>;
}

export interface FrameEmptyProps {
  dark?: boolean;
  children?: ComponentChildren;
}

export function FrameEmpty({ dark, children }: FrameEmptyProps) {
  if (dark) return <div class="term-empty">{children}</div>;
  return (
    <div class="frame-empty">
      {children && <span>{children}</span>}
    </div>
  );
}
