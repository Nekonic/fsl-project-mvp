import { createContext } from "preact";
import { useContext, useEffect } from "preact/hooks";

export interface DockHead {
  title: string;
  meta?: string;
  empty?: boolean;
}

export const DockTitle = createContext<(head: DockHead) => void>(() => undefined);

export function useDockTitle(title: string, meta?: string, empty = false): void {
  const name = useContext(DockTitle);
  useEffect(() => name({ title, meta, empty }), [name, title, meta, empty]);
}
