import { useRef } from "preact/hooks";
import { cx } from "./classes";

export interface CodeEditorProps {
  value: string;
  onValue: (value: string) => void;
  label: string;
  badLines?: Set<number>;
  bad?: boolean;
  minLines?: number;
  readOnly?: boolean;
}

export function CodeEditor({ value, onValue, label, badLines, bad, minLines = 1, readOnly = false }: CodeEditorProps) {
  const lines = Math.max(minLines, value.split("\n").length);
  const gutter = useRef<HTMLDivElement>(null);
  const followText = (text: HTMLTextAreaElement) => {
    if (gutter.current) gutter.current.style.transform = text.scrollTop ? `translateY(${-text.scrollTop}px)` : "";
  };
  return (
    <div class={cx("editor", minLines > 1 && "editor-tall", bad && "is-bad")}>
      <div ref={gutter} class="editor-gutter" aria-hidden="true">
        {Array.from({ length: lines }, (_, index) => <span key={index} class={badLines?.has(index + 1) ? "is-bad" : undefined}>{index + 1}</span>)}
      </div>
      <textarea class="editor-text" rows={lines} wrap="off" spellcheck={false} aria-label={label} value={value} readOnly={readOnly}
        onScroll={(event) => followText(event.currentTarget as HTMLTextAreaElement)}
        onInput={(event) => onValue((event.currentTarget as HTMLTextAreaElement).value)} />
    </div>
  );
}
