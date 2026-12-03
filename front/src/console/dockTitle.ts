import { createContext } from "preact";
import { useContext, useLayoutEffect } from "preact/hooks";

export interface DockHead {
  title: string;
  meta?: string;
  empty?: boolean;
}

export const DockTitle = createContext<(head: DockHead) => void>(() => undefined);

export function useDockTitle(title: string, meta?: string, empty = false): void {
  const name = useContext(DockTitle);
  useLayoutEffect(() => name({ title, meta, empty }), [name, title, meta, empty]);
}
