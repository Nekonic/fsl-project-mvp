import { useEffect, useState } from "preact/hooks";

let lowest = Number.NEGATIVE_INFINITY;
let highest = Number.POSITIVE_INFINITY;

export const DATE_HEADER_STEP_MS = 1_000;

export function noteServerDate(header: string | null, sentAt: number, receivedAt: number): void {
  if (!header) return;
  const said = Date.parse(header);
  if (Number.isNaN(said)) return;
  const low = said - receivedAt;
  const high = said + DATE_HEADER_STEP_MS - sentAt;
  const nextLow = Math.max(lowest, low);
  const nextHigh = Math.min(highest, high);
  if (nextLow <= nextHigh) {
    lowest = nextLow;
    highest = nextHigh;
    return;
  }
  lowest = low;
  highest = high;
}

export function serverOffsetMs(): number {
  if (!Number.isFinite(lowest) || !Number.isFinite(highest)) return 0;
  return Math.round((lowest + highest) / 2);
}

export function serverNow(): number {
  return Date.now() + serverOffsetMs();
}

export function forgetServerClock(): void {
  lowest = Number.NEGATIVE_INFINITY;
  highest = Number.POSITIVE_INFINITY;
}

export function useServerNow(ticking: boolean, everyMs: number): number {
  const [, setTicks] = useState(0);
  useEffect(() => {
    if (!ticking) return undefined;
    const timer = setInterval(() => setTicks((was) => was + 1), everyMs);
    return () => clearInterval(timer);
  }, [ticking, everyMs]);
  return serverNow();
}
