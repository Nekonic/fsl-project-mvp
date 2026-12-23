import type { RefObject } from "preact";
import { useLayoutEffect } from "preact/hooks";

const focus = HTMLElement.prototype.focus;

function focusWhenShown(this: HTMLElement, options?: FocusOptions): void {
  if (!this.ownerDocument.defaultView?.frameElement?.closest("[inert]")) focus.call(this, options);
}

function guardKeyboard(frame: HTMLIFrameElement | null): void {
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
