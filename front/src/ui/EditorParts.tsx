import type { ComponentChildren } from "preact";
import { useEffect, useRef } from "preact/hooks";
import { Button, Link, type ButtonTone } from "./Button";
import type { Option } from "./Field";
import { cx } from "./classes";
import { Text, type TextTone } from "./Text";

export function Split({ list, children }: { list: ComponentChildren; children: ComponentChildren }) {
  return (
    <div class="split">
      {list}
      <div class="split-main">{children}</div>
    </div>
  );
}

export function EditorCard({ children }: { children: ComponentChildren }) {
  return <section class="card editor-card">{children}</section>;
}

export interface EditorHeadProps {
  title: ComponentChildren;
  state?: ComponentChildren;
  actions?: ComponentChildren;
}

export function EditorHead({ title, state, actions }: EditorHeadProps) {
  return (
    <div class="editor-head">
      <div class="editor-head-text">
        <h2 class="editor-heading">{title}</h2>
        {state}
      </div>
      {actions && <div class="editor-actions">{actions}</div>}
    </div>
  );
}

export interface EditorStripProps {
  tone?: "plain" | "danger" | "ok";
  title?: ComponentChildren;
  action?: ComponentChildren;
  children?: ComponentChildren;
}

export function EditorStrip({ tone = "plain", title, action, children }: EditorStripProps) {
  if (title && tone === "plain") {
    return (
      <div class="editor-strip editor-strip-block">
        <p class="editor-strip-title">{title}</p>
        {children}
      </div>
    );
  }
  return (
    <div class={cx("editor-strip", tone !== "plain" && `editor-strip-${tone}`)} role={tone === "danger" ? "alert" : undefined}>
      {title && <span>{title}</span>}
      {children}
      {action && <span class="editor-strip-action">{action}</span>}
    </div>
  );
}

export function EditorFold({ title, open, onOpen, children }: { title: ComponentChildren; open: boolean; onOpen: (open: boolean) => void; children: ComponentChildren }) {
  return (
    <details class="editor-fold" open={open} onToggle={(event) => onOpen(event.currentTarget.open)}>
      <summary>{title}</summary>
      {children}
    </details>
  );
}

export interface EditorSectionProps {
  ruled?: boolean;
  title?: ComponentChildren;
  action?: ComponentChildren;
  children: ComponentChildren;
}

export function EditorSection({ ruled, title, action, children }: EditorSectionProps) {
  return (
    <div class={cx("editor-section", ruled && "is-ruled")}>
      {title && <div class="editor-section-head"><h3 class="editor-section-title">{title}</h3>{action}</div>}
      {children}
    </div>
  );
}

export interface TabItem {
  id: string;
  label: ComponentChildren;
  href: string;
  note?: ComponentChildren;
}

export function Tabs({ items, value, label }: { items: TabItem[]; value: string; label: string }) {
  return (
    <nav class="tabs" aria-label={label}>
      {items.map((item) => (
        <Link key={item.id} href={item.href} className="tab" current={item.id === value} keepScroll>
          {item.label}
          {item.note && <Text tone="danger" small>{item.note}</Text>}
        </Link>
      ))}
    </nav>
  );
}

export function TabPanel({ shown, label, children }: { shown: boolean; label: string; children: ComponentChildren }) {
  return <section class="editor-section tab-panel" aria-label={label} hidden={!shown}>{children}</section>;
}

export function Fields({ disabled, children }: { disabled: boolean; children: ComponentChildren }) {
  return <fieldset class="fields" disabled={disabled}>{children}</fieldset>;
}

export function FieldNote({ children }: { children?: ComponentChildren }) {
  if (!children) return null;
  return <p class="field-error">{children}</p>;
}

export function EditorGroup({ label, wide, children }: { label: ComponentChildren; wide?: boolean; children: ComponentChildren }) {
  return (
    <div class={cx("editor-group", wide && "span-2")}>
      <span class="label">{label}</span>
      {children}
    </div>
  );
}

export interface ChipsProps {
  value: string;
  options: Option[];
  onValue: (value: string) => void;
  label?: string;
}

export function Chips({ value, options, onValue, label }: ChipsProps) {
  return (
    <div class="chips" role="group" aria-label={label}>
      {options.map((option) => (
        <button key={option.value} type="button" class="btn btn-sm btn-ghost chip" aria-pressed={option.value === value} onClick={() => onValue(option.value)}>
          {option.label}
        </button>
      ))}
    </div>
  );
}

export interface PickItem {
  id: number | string;
  title: ComponentChildren;
  sub?: ComponentChildren[];
  state?: { tone: TextTone; text: ComponentChildren };
  href: string;
  current: boolean;
}

export interface PickGroup {
  head?: PickItem;
  title?: ComponentChildren;
  action?: ComponentChildren;
  items: PickItem[];
}

function PickRow({ item }: { item: PickItem }) {
  return (
    <Link href={item.href} className="pick-row" current={item.current}>
      <span class="pick-main">
        <span class="pick-title">{item.title}</span>
        {item.sub?.map((line, place) => <span key={place} class="pick-sub">{line}</span>)}
      </span>
      {item.state && <Text tone={item.state.tone}>{item.state.text}</Text>}
    </Link>
  );
}

export function PickList({ groups, title, actions, beside }: { groups: PickGroup[]; title?: ComponentChildren; actions?: ComponentChildren; beside?: boolean }) {
  const list = useRef<HTMLElement>(null);
  const current = groups.flatMap((group) => [group.head, ...group.items]).find((item) => item?.current)?.href;
  useEffect(() => {
    const box = list.current;
    const row = box?.querySelector<HTMLElement>("[aria-current]");
    if (!box || !row) return;
    const above = row.offsetTop < box.scrollTop;
    const below = row.offsetTop + row.offsetHeight > box.scrollTop + box.clientHeight;
    if (above || below) box.scrollTop = row.offsetTop - box.clientHeight / 2;
  }, [current]);
  return (
    <aside ref={list} class={cx("card editor-card", beside && "is-beside")}>
      {actions && <div class="pick-actions">{title && <span class="pick-actions-title">{title}</span>}{actions}</div>}
      {groups.map((group, index) => (
        <div key={index} class="pick-group">
          {group.head && <PickRow item={group.head} />}
          {group.title && <div class="list-group"><span>{group.title}</span>{group.action}</div>}
          {group.items.map((item) => <PickRow key={item.id} item={item} />)}
        </div>
      ))}
    </aside>
  );
}

export function WithUnit({ unit, children }: { unit: ComponentChildren; children: ComponentChildren }) {
  return <span class="with-unit">{children}<span>{unit}</span></span>;
}

export interface FilePickProps {
  label: ComponentChildren;
  busy?: boolean;
  small?: boolean;
  tone?: ButtonTone;
  accept?: string;
  onFile: (file: File) => void;
}

export function FilePick({ label, busy, small, tone, accept = "application/json,.json", onFile }: FilePickProps) {
  const input = useRef<HTMLInputElement>(null);
  return (
    <>
      <input ref={input} type="file" accept={accept} hidden
        onChange={(event) => {
          const picked = (event.currentTarget as HTMLInputElement).files?.[0];
          if (picked) onFile(picked);
          (event.currentTarget as HTMLInputElement).value = "";
        }} />
      <Button small={small} tone={tone} busy={busy} onClick={() => input.current?.click()}>{label}</Button>
    </>
  );
}

export interface FileChoice {
  path: string;
  bad?: boolean;
}

export function FilePane({ files, current, onPick, label, children }: { files: FileChoice[]; current: string; onPick: (path: string) => void; label?: string; children: ComponentChildren }) {
  return (
    <div class="file-pane">
      <div class="file-choices" role="group" aria-label={label}>
        {files.map((file) => (
          <button key={file.path} type="button" class={cx("file-choice", file.bad && "is-bad")} aria-pressed={file.path === current} title={file.path} onClick={() => onPick(file.path)}>
            <span class="file-choice-name">{file.path.split("/").pop() ?? file.path}</span>
          </button>
        ))}
      </div>
      <div class="file-pane-main">{children}</div>
    </div>
  );
}
