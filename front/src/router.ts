import { useEffect, useRef, useState } from "preact/hooks";

export interface Place {
  path: string;
  search: URLSearchParams;
  hash: string;
}

const listeners = new Set<() => void>();
const leaveGuards = new Set<(to: Place) => string | null>();

function placeAt(address: string): Place {
  const url = new URL(address, location.href);
  return { path: url.pathname, search: url.searchParams, hash: url.hash.slice(1) };
}

export function here(): Place {
  return placeAt(location.href);
}

function address(): string {
  return location.pathname + location.search + location.hash;
}

let shown = typeof window !== "undefined" ? address() : "";

function told(): void {
  shown = address();
  listeners.forEach((listener) => listener());
}

function wentBack(): void {
  if (address() !== shown && !mayLeave(here())) {
    history.pushState(null, "", shown);
    return;
  }
  told();
}

if (typeof window !== "undefined") window.addEventListener("popstate", wentBack);

export function forgetRouting(): void {
  listeners.clear();
  leaveGuards.clear();
  shown = address();
}

function mayLeave(to: Place): boolean {
  const warnings = new Set([...leaveGuards].map((guard) => guard(to)));
  return [...warnings].every((warning) => !warning || window.confirm(warning));
}

export function useLeaveGuard(warning: string | null, keptAt: (to: Place) => boolean): void {
  const held = useRef(warning);
  held.current = warning;
  const kept = useRef(keptAt);
  kept.current = keptAt;
  useEffect(() => {
    const guard = (to: Place) => (held.current && !kept.current(to) ? held.current : null);
    const unloading = (event: BeforeUnloadEvent) => {
      if (!held.current) return;
      event.preventDefault();
      event.returnValue = held.current;
    };
    leaveGuards.add(guard);
    window.addEventListener("beforeunload", unloading);
    return () => {
      leaveGuards.delete(guard);
      window.removeEventListener("beforeunload", unloading);
    };
  }, []);
}

export function wouldAsk(to: string): boolean {
  return [...leaveGuards].some((guard) => guard(placeAt(to)));
}

export function askToLeave(to: string): boolean {
  return mayLeave(placeAt(to));
}

export function navigate(to: string, replace = false, keepScroll = false): void {
  if (to === address() || !askToLeave(to)) return;
  moveTo(to, replace, keepScroll);
}

export function moveTo(to: string, replace = false, keepScroll = false): void {
  if (to === address()) return;
  if (replace) history.replaceState(null, "", to);
  else history.pushState(null, "", to);
  if (!keepScroll && (!to.includes("#") || to.split("#")[0] !== location.pathname)) window.scrollTo(0, 0);
  told();
}

export function setSearch(changes: Record<string, string | null>): void {
  const search = new URLSearchParams(location.search);
  for (const [name, value] of Object.entries(changes)) {
    if (value) search.set(name, value);
    else search.delete(name);
  }
  const text = search.toString();
  history.replaceState(null, "", `${location.pathname}${text ? `?${text}` : ""}${location.hash}`);
  told();
}

export function setHash(hash: string): void {
  history.replaceState(null, "", `${location.pathname}${location.search}${hash ? `#${hash}` : ""}`);
  told();
}

export function usePlace(): Place {
  const [place, setPlace] = useState(here);
  useEffect(() => {
    const changed = () => setPlace(here());
    listeners.add(changed);
    return () => {
      listeners.delete(changed);
    };
  }, []);
  return place;
}

export type Params = Record<string, string>;

export function matched(pattern: string, path: string): Params | null {
  const want = pattern.split("/").filter(Boolean);
  const got = path.split("/").filter(Boolean);
  if (want.length !== got.length) return null;
  const params: Params = {};
  for (let index = 0; index < want.length; index += 1) {
    const part = want[index] as string;
    const value = got[index] as string;
    if (part.startsWith(":")) params[part.slice(1)] = decodeURIComponent(value);
    else if (part !== value) return null;
  }
  return params;
}

export function followLink(event: MouseEvent, href: string, keepScroll = false): void {
  if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  if (!href.startsWith("/")) return;
  event.preventDefault();
  navigate(href, false, keepScroll);
}

export function usePaneShownAgain(pane: string, onShown: () => void): void {
  const place = usePlace();
  const shown = place.hash === pane;
  const was = useRef(shown);
  const latest = useRef(onShown);
  latest.current = onShown;
  useEffect(() => {
    if (shown && !was.current) latest.current();
    was.current = shown;
  }, [shown]);
}
