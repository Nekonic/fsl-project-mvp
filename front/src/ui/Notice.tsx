import type { ComponentChildren } from "preact";
import { errorsTold, type ErrorShape, type ToldError } from "../strings";
import { Link } from "./Button";
import { cx } from "./classes";

export type NoticeTone = "plain" | "danger" | "warn" | "ok" | "info";

export interface NoticeProps {
  tone?: NoticeTone;
  title?: ComponentChildren;
  detail?: ComponentChildren;
  action?: ComponentChildren;
  children?: ComponentChildren;
}

export function Notice({ tone = "plain", title, detail, action, children }: NoticeProps) {
  return (
    <div class={cx("notice", tone !== "plain" && `notice-${tone}`)} role={tone === "danger" ? "alert" : undefined}>
      {title && <b class="notice-title">{title}</b>}
      {children && <span>{children}</span>}
      {action && <span class="notice-action">{action}</span>}
      {detail && <span class="notice-detail">{detail}</span>}
    </div>
  );
}

export interface ErrorNoticeProps {
  error: ErrorShape | null | undefined;
}

function Told({ text, tool }: ToldError) {
  return <>{text}{tool && <code class="notice-tool">{tool}</code>}</>;
}

export function ErrorNotice({ error }: ErrorNoticeProps) {
  const told = errorsTold(error);
  if (!told.length) return null;
  return (
    <Notice tone="danger">
      {told.length === 1 ? <Told {...told[0]!} /> : <ul>{told.map((one, index) => <li key={index}><Told {...one} /></li>)}</ul>}
    </Notice>
  );
}

export interface ErrorListProps {
  items: Array<{ path: string; text: string; href?: string }>;
}

export function ErrorList({ items }: ErrorListProps) {
  if (!items.length) return null;
  return (
    <ul class="error-list">
      {items.map((item, index) => (
        <li key={index}>
          {item.path && <>{item.href
            ? <Link className="error-path" href={item.href} keepScroll>{item.path}</Link>
            : <span class="error-path">{item.path}</span>}{" "}</>}
          {item.text}
        </li>
      ))}
    </ul>
  );
}

