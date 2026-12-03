import type { ComponentChildren } from "preact";
import { useEffect, useRef } from "preact/hooks";

export function InView({ when, children }: { when: unknown; children: ComponentChildren }) {
  const held = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (when) held.current?.scrollIntoView?.({ block: "nearest", behavior: "smooth" });
  }, [when]);
  return <div ref={held}>{children}</div>;
}
