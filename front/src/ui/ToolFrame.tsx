import type { RefObject } from "preact";
import { useLayoutEffect } from "preact/hooks";

const focus = HTMLElement.prototype.focus;

function focusWhenShown(this: HTMLElement, options?: FocusOptions): void {
  if (!this.ownerDocument.defaultView?.frameElement?.closest("[inert]")) focus.call(this, options);
}

export function pageIn(frame: HTMLIFrameElement | null): Document | null | undefined {
  try {
    return frame?.contentDocument;
  } catch {
    return null;
  }
}

export function frameFailed(frame: HTMLIFrameElement | null): boolean {
  const page = pageIn(frame);
  if (page === undefined || page === null) return page === null;
  return !page.querySelector("script") && /\b5\d\d\b/.test(page.body?.textContent ?? "");
}

function guardKeyboard(frame: HTMLIFrameElement | null): void {
  if (!pageIn(frame)) return;
  const page = frame?.contentWindow as (Window & typeof globalThis) | null | undefined;
  if (page?.HTMLElement) page.HTMLElement.prototype.focus = focusWhenShown;
}

export interface ToolFrameProps {
  frameRef: RefObject<HTMLIFrameElement>;
  class: string;
  src: string;
  title: string;
}

export function ToolFrame({ frameRef, class: name, src, title }: ToolFrameProps) {
  useLayoutEffect(() => guardKeyboard(frameRef.current), [frameRef]);
  return <iframe ref={frameRef} class={name} src={src} title={title} onLoad={() => guardKeyboard(frameRef.current)} />;
}
