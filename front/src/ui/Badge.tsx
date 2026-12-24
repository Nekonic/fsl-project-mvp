import type { ComponentChildren } from "preact";
import { cx } from "./classes";

export type BadgeTone = "neutral" | "info" | "ok" | "ok-strong" | "warn" | "danger" | "danger-strong" | "pass" | "fail";

export interface BadgeProps {
  tone?: BadgeTone;
  mono?: boolean;
  children: ComponentChildren;
}

export function Badge({ tone = "neutral", mono, children }: BadgeProps) {
  return <span class={cx("badge", `badge-${tone}`, mono && "badge-mono")}>{children}</span>;
}
