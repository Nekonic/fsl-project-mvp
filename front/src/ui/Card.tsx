import type { ComponentChildren } from "preact";
import { cx } from "./classes";

export interface CardProps {
  pad?: "none" | "sm" | "md";
  list?: boolean;
  children: ComponentChildren;
}

export function Card({ pad = "none", list, children }: CardProps) {
  return (
    <div class={cx("card", pad === "md" && "card-pad", pad === "sm" && "card-pad-sm", list && "card-list")}>
      {children}
    </div>
  );
}

export interface CardHeadProps {
  title: ComponentChildren;
  meta?: ComponentChildren;
  actions?: ComponentChildren;
}

export function CardHead({ title, meta, actions }: CardHeadProps) {
  return (
    <div class="card-head">
      <h2>{title}</h2>
      {meta !== undefined && <span class="small">{meta}</span>}
      {actions && <div class="card-actions">{actions}</div>}
    </div>
  );
}

export function CardTitle({ children }: { children: ComponentChildren }) {
  return <h1 class="card-title">{children}</h1>;
}

export interface SectionProps {
  title?: ComponentChildren;
  large?: boolean;
  children?: ComponentChildren;
}

export function Section({ title, large, children }: SectionProps) {
  return (
    <section>
      {title && (
        <div class="section-head">
          <h2 class={large ? "section-title-lg" : "section-title"}>{title}</h2>
        </div>
      )}
      {children}
    </section>
  );
}

export function Group({ children }: { children: ComponentChildren }) {
  return <section class="group">{children}</section>;
}

export interface StackProps {
  gap?: "sm" | "md" | "lg";
  children: ComponentChildren;
}

export function Stack({ gap = "md", children }: StackProps) {
  return <div class={gap === "sm" ? "stack-sm" : gap === "lg" ? "stack-lg" : "stack"}>{children}</div>;
}

export function Row({ children }: { children: ComponentChildren }) {
  return <div class="row">{children}</div>;
}

export interface ColumnsProps {
  shape?: "main-side" | "two";
  children: ComponentChildren;
}

export function Columns({ shape = "main-side", children }: ColumnsProps) {
  return <div class={cx("columns", `columns-${shape}`)}>{children}</div>;
}
