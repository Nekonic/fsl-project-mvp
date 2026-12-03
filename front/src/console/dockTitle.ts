import { createContext } from "preact";
import { useContext, useEffect } from "preact/hooks";

export interface DockHead {
  title: string;
  meta?: string;
}

export const DockTitle = createContext<(head: DockHead) => void>(() => undefined);

export function useDockTitle(title: string, meta?: string): void {
  const name = useContext(DockTitle);
  useEffect(() => name({ title, meta }), [name, title, meta]);
}
