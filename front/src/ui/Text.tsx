import type { ComponentChildren } from "preact";
import { cx } from "./classes";

export type TextTone = "heading" | "ok" | "warn" | "danger" | "info" | "attack" | "defence";

export interface TextProps {
  tone?: TextTone;
  mono?: boolean;
  strong?: boolean;
  small?: boolean;
  tiny?: boolean;
  cut?: boolean;
  clamp?: boolean;
  title?: string;
  children: ComponentChildren;
}

export function Text({ tone, mono, strong, small, tiny, cut, clamp, title, children }: TextProps) {
  return (
    <span class={cx(tone && `tone-${tone}`, mono && "mono num", strong && "strong", small && "small", tiny && "tiny", cut && "ellipsis", clamp && "clamp") || undefined} title={title}>
      {children}
    </span>
  );
}

export function Parts({ items }: { items: ComponentChildren[] }) {
  return <span class="parts">{items.map((item, index) => <span key={index} class="part">{item}</span>)}</span>;
}

export function Prose({ children }: { children: ComponentChildren }) {
  return <p class="prose">{children}</p>;
}

const WEB_ADDRESS = /(https?:\/\/[^\s()<>]+)/;

export function Linked({ text }: { text: string }) {
  return (
    <>
      {text.split(WEB_ADDRESS).map((part, index) => (index % 2
        ? <a key={index} href={part} target="_blank" rel="noopener noreferrer">{part}</a>
        : part))}
    </>
  );
}

export type WrittenBlock =
  | { kind: "heading"; text: string }
  | { kind: "list"; items: string[] }
  | { kind: "paragraph"; text: string };

const HEADING_LINE = /^#{1,6}\s+(.+)$/;
const BOLD_LINE = /^\*\*(.+)\*\*$/;
const LIST_LINE = /^[-*]\s+(.+)$/;

export function writtenBlocks(text: string): WrittenBlock[] {
  const blocks: WrittenBlock[] = [];
  for (const raw of text.split(/\r?\n/)) {
    const line = raw.trim();
    const last = blocks[blocks.length - 1];
    if (!line) {
      blocks.push({ kind: "paragraph", text: "" });
      continue;
    }
    const heading = HEADING_LINE.exec(line) ?? BOLD_LINE.exec(line);
    const item = LIST_LINE.exec(line);
    if (heading) blocks.push({ kind: "heading", text: (heading[1] as string).trim() });
    else if (item && last?.kind === "list") last.items.push(item[1] as string);
    else if (item) blocks.push({ kind: "list", items: [item[1] as string] });
    else if (last?.kind === "paragraph" && last.text) last.text = `${last.text}\n${line}`;
    else blocks.push({ kind: "paragraph", text: line });
  }
  return blocks.filter((block) => block.kind !== "paragraph" || block.text);
}

export function Written({ text }: { text: string }) {
  return (
    <div class="written">
      {writtenBlocks(text).map((block, index) => {
        if (block.kind === "heading") return <h4 key={index} class="written-heading">{block.text}</h4>;
        if (block.kind === "list") return <ul key={index} class="written-list">{block.items.map((item, at) => <li key={at}><Linked text={item} /></li>)}</ul>;
        return <p key={index} class="prose"><Linked text={block.text} /></p>;
      })}
    </div>
  );
}

export function Label({ children }: { children: ComponentChildren }) {
  return <span class="label">{children}</span>;
}

export function Subhead({ children }: { children: ComponentChildren }) {
  return <h3 class="subhead">{children}</h3>;
}

export function Code({ wrap, children }: { wrap?: boolean; children: ComponentChildren }) {
  return <pre class={cx("code", wrap && "code-wrap")}>{children}</pre>;
}

export interface ProgressProps {
  value: number;
  max: number;
  label?: string;
}

export function Progress({ value, max, label }: ProgressProps) {
  const share = max > 0 ? Math.max(0, Math.min(100, (value / max) * 100)) : 0;
  return (
    <div class="progress" role="progressbar" aria-valuemin={0} aria-valuemax={max} aria-valuenow={value} aria-label={label}>
      <i style={{ width: `${share}%` }} />
    </div>
  );
}

export interface StatProps {
  label: ComponentChildren;
  value: ComponentChildren;
}

export function Stat({ label, value }: StatProps) {
  return (
    <span class="stat">
      <span class="stat-label">{label}</span>
      <b class="stat-value">{value}</b>
    </span>
  );
}

export function Stats({ children }: { children: ComponentChildren }) {
  return <div class="stats">{children}</div>;
}

export interface KeyValueProps {
  items: Array<[ComponentChildren, ComponentChildren]>;
  facts?: boolean;
  inline?: boolean;
}

export function KeyValue({ items, facts, inline }: KeyValueProps) {
  if (inline) {
    return <dl class="facts-inline">{items.map(([name, value], index) => <div key={index}><dt>{name}</dt><dd>{value}</dd></div>)}</dl>;
  }
  if (facts) {
    return <dl class="facts">{items.map(([name, value], index) => <div key={index}><dt>{name}</dt><dd>{value}</dd></div>)}</dl>;
  }
  return <dl class="kv">{items.map(([name, value], index) => [<dt key={`k${index}`}>{name}</dt>, <dd key={`v${index}`}>{value}</dd>])}</dl>;
}

export function Loading({ children }: { children: ComponentChildren }) {
  return <p class="loading" aria-busy="true">{children}</p>;
}
