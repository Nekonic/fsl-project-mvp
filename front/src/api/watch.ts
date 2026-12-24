import { api, ApiError, urlOf } from "./client";
import type { paths } from "./schema";

export const ALLOCATION_STREAM_PATH = "/api/allocations/{allocation_id}/stream/" satisfies keyof paths;
export const RANGE_STREAM_PATH = "/api/staff/range/stream/" satisfies keyof paths;
export const ROUNDS_STREAM_PATH = "/api/rounds/stream/" satisfies keyof paths;
export const REOPEN_AFTER_MS = 3_000;
export const REOPEN_AT_MOST_MS = 30_000;
const PASSING_STATUSES = new Set([0, 429, 502, 503, 504]);

export interface AllocationState {
  ready: boolean;
  closed: boolean;
  settled: boolean;
}

interface Watched<S> {
  url: () => string;
  probe: () => Promise<unknown>;
  onState: (state: S) => void;
  onMessage?: (data: string) => void;
  settled?: (state: S) => boolean;
  gone?: (error: unknown) => boolean;
  onGone?: () => void;
}

export function passes(error: unknown): boolean {
  return error instanceof ApiError && PASSING_STATUSES.has(error.status);
}

export function watch<S>({ gone = (error) => !passes(error), ...watched }: Watched<S>): () => void {
  let source: EventSource | null = null;
  let reopening: ReturnType<typeof setTimeout> | null = null;
  let failures = 0;
  let stopped = false;
  const stop = () => {
    stopped = true;
    source?.close();
    source = null;
    if (reopening) clearTimeout(reopening);
    reopening = null;
  };
  const reopen = async () => {
    reopening = null;
    try {
      await watched.probe();
    } catch (error) {
      if (!stopped && gone(error)) {
        stop();
        watched.onGone?.();
        return;
      }
    }
    open();
  };
  const open = () => {
    if (stopped) return;
    const made = new EventSource(watched.url());
    source = made;
    made.addEventListener("state", (message) => {
      if (stopped || source !== made) return;
      const state = JSON.parse((message as MessageEvent<string>).data) as S;
      failures = 0;
      if (watched.settled?.(state)) stop();
      watched.onState(state);
    });
    made.onmessage = (message: MessageEvent<string>) => watched.onMessage?.(message.data);
    made.onerror = () => {
      if (source !== made || made.readyState !== EventSource.CLOSED) return;
      made.close();
      source = null;
      failures += 1;
      reopening = setTimeout(() => void reopen(), Math.min(REOPEN_AFTER_MS * 2 ** (failures - 1), REOPEN_AT_MOST_MS));
    };
  };
  open();
  return stop;
}

export function watchAllocation(allocation: number, onState: (state: AllocationState) => void): () => void {
  return watch<AllocationState>({
    url: () => urlOf(ALLOCATION_STREAM_PATH, { allocation_id: allocation }),
    probe: () => api.get("/api/allocations/{allocation_id}/", { params: { allocation_id: allocation } }),
    onState,
    settled: (state) => state.settled,
  });
}

export function watchRange(onState: () => void): () => void {
  return watch<unknown>({ url: () => urlOf(RANGE_STREAM_PATH), probe: () => api.get("/api/staff/range/"), onState });
}

export function watchRounds(onState: () => void): () => void {
  return watch<unknown>({ url: () => urlOf(ROUNDS_STREAM_PATH), probe: () => api.get("/api/rounds/", { query: { mine: true } }), onState });
}

export function untilAllocation<T>(allocation: number, read: () => Promise<T>, done: (value: T) => boolean, signal: AbortSignal): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    let finished = false;
    let reading = false;
    let again = false;
    let stopWatching: () => void = () => undefined;
    const end = (settle: () => void) => {
      if (finished) return;
      finished = true;
      stopWatching();
      signal.removeEventListener("abort", aborted);
      settle();
    };
    const aborted = () => end(() => reject(new DOMException("aborted", "AbortError")));
    const look = async (): Promise<void> => {
      if (reading) {
        again = true;
        return;
      }
      reading = true;
      try {
        do {
          again = false;
          let value: T;
          try {
            value = await read();
          } catch (error) {
            if (!passes(error)) end(() => reject(error));
            continue;
          }
          if (done(value)) end(() => resolve(value));
        } while (again && !finished);
      } finally {
        reading = false;
      }
    };
    if (signal.aborted) {
      aborted();
      return;
    }
    signal.addEventListener("abort", aborted, { once: true });
    stopWatching = watchAllocation(allocation, () => void look());
    void look();
  });
}
