import { createContext } from "preact";
import { useContext, useEffect } from "preact/hooks";

export const DockTitle = createContext<(title: string) => void>(() => undefined);

export function useDockTitle(title: string): void {
  const name = useContext(DockTitle);
  useEffect(() => name(title), [name, title]);
}
