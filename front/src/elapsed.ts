import { useEffect, useState } from "preact/hooks";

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
