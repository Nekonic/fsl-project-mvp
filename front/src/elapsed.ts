import { useEffect, useRef, useState } from "preact/hooks";

export const ELAPSED_TICK_MS = 1_000;

const firstSeen = new Map<string, number>();

export function elapsedSince(key: string, now = Date.now()): number {
  const since = firstSeen.get(key) ?? now;
  if (!firstSeen.has(key)) firstSeen.set(key, since);
  return Math.max(0, Math.round((now - since) / 1000));
}

export function forgetElapsed(key: string): void {
  firstSeen.delete(key);
}

export function useElapsedSeconds(key: string | null): number {
  const [, setTick] = useState(0);
  useEffect(() => {
    if (key === null) return undefined;
    const timer = setInterval(() => setTick((was) => was + 1), ELAPSED_TICK_MS);
    return () => {
      clearInterval(timer);
    };
  }, [key]);
  return key === null ? 0 : elapsedSince(key);
}

export function localNow(): number {
  return Date.now();
}

export function useSecondsSince(since: number): number {
  const [, setTick] = useState(0);
  useEffect(() => {
    const timer = setInterval(() => setTick((was) => was + 1), ELAPSED_TICK_MS);
    return () => clearInterval(timer);
  }, [since]);
  return Math.max(0, Math.floor((Date.now() - since) / 1000));
}

export function useSecondsWhile(active: boolean): number {
  const since = useRef<number | null>(null);
  const [, setTick] = useState(0);
  if (active && since.current === null) since.current = Date.now();
  if (!active) since.current = null;
  useEffect(() => {
    if (!active) return undefined;
    const timer = setInterval(() => setTick((was) => was + 1), ELAPSED_TICK_MS);
    return () => clearInterval(timer);
  }, [active]);
  return since.current === null ? 0 : Math.max(0, Math.floor((Date.now() - since.current) / 1000));
}
