import type { ComponentChildren } from "preact";

export interface TaskProps {
  title: ComponentChildren;
  side?: ComponentChildren;
  children?: ComponentChildren;
}

export function Task({ title, side, children }: TaskProps) {
  return (
    <section class="task">
      <div class="task-head">
        <h2>{title}</h2>
        {side !== undefined && <div class="task-side">{side}</div>}
      </div>
      {children !== undefined && <div class="task-body">{children}</div>}
    </section>
  );
}
