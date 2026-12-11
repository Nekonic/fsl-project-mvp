import { useCallback, useEffect, useRef, useState } from "preact/hooks";
import { api, ApiError, waitUntil } from "../../api/client";
import type { CheckLine, RequestEntry, TriedKind, TryAnswer, TryRange } from "./wargameDocument";
import { triedEntry } from "./wargameDocument";

export const RANGE_BUILDING_EVERY_MS = 3_000;
export const RANGE_OPEN_EVERY_MS = 30_000;
export const RANGE_READY_WITHIN_MS = 30 * 60_000;
export const TRY_TIMEOUT_MS = 20 * 60_000;
export const CHECK_EVERY_MS = 3_000;

export type WargameCheck = {
  version: number;
  check_state: string;
  state: string | null;
  started: string | null;
  lines: CheckLine[];
};

function failedAs(failed: unknown): ApiError {
  return failed instanceof ApiError ? failed : new ApiError(0, [{ path: "", code: "network" }]);
}

export const BUILD_FAILED = "range_build_failed";

function readRange(wargameId: string, signal: AbortSignal): Promise<TryRange> {
  return api.get("/api/staff/wargames/{wargame_id}/range/", { params: { wargame_id: wargameId }, signal });
}

export function rangeOpen(range: TryRange | null): range is TryRange {
  return range !== null && range.state !== "closed";
}

export function buildFailed(range: TryRange | null): boolean {
  return range !== null && range.state === "closed" && range.closed_reason === BUILD_FAILED;
}

function notReady(range: TryRange): ApiError {
  return new ApiError(409, [{ path: "range", code: buildFailed(range) ? BUILD_FAILED : "allocation_closed" }]);
}

export interface TryHeld {
  key: string;
  answer?: TryAnswer;
  error?: ApiError;
}

export function tryKey(kind: TriedKind, name: string): string {
  return `${kind}:${name}`;
}

export function useWritingRange(wargameId: string | null) {
  const [range, setRange] = useState<TryRange | null>(null);
  const [error, setError] = useState<ApiError | undefined>(undefined);
  const [busy, setBusy] = useState(false);
  const [trying, setTrying] = useState<string | null>(null);
  const [tries, setTries] = useState<Record<string, TryHeld>>({});
  const [opening, setOpening] = useState(false);
  const [waiting, setWaiting] = useState(false);
  const left = useRef(new AbortController());
  useEffect(() => {
    const leaving = left.current;
    return () => leaving.abort();
  }, []);
  const alive = () => !left.current.signal.aborted;

  const reread = useCallback(async () => {
    if (!wargameId) return null;
    try {
      const said = await readRange(wargameId, left.current.signal);
      if (alive()) setRange(said);
      return said;
    } catch (failed) {
      if (failed instanceof ApiError && failed.status === 404) {
        if (alive()) setRange(null);
        return null;
      }
      throw failed;
    }
  }, [wargameId]);

  useEffect(() => {
    setRange(null);
    setTries({});
    reread().catch(() => undefined);
  }, [reread]);

  const state = range?.state;
  useEffect(() => {
    if (!state || state === "closed" || waiting) return undefined;
    const timer = setInterval(() => reread().catch(() => undefined), state === "building" ? RANGE_BUILDING_EVERY_MS : RANGE_OPEN_EVERY_MS);
    return () => clearInterval(timer);
  }, [state, waiting, reread]);

  const opened = useCallback(async (): Promise<TryRange | null> => {
    if (!wargameId) return null;
    setOpening(true);
    try {
      const made = await api.post("/api/staff/wargames/{wargame_id}/range/", { params: { wargame_id: wargameId }, signal: left.current.signal });
      if (alive()) setRange(made);
      return made;
    } catch (failed) {
      if (failed instanceof ApiError && failed.status === 409) return reread();
      throw failed;
    } finally {
      if (alive()) setOpening(false);
    }
  }, [wargameId, reread]);

  const open = useCallback(async () => {
    setBusy(true);
    setError(undefined);
    try {
      await opened();
    } catch (failed) {
      setError(failedAs(failed));
    } finally {
      setBusy(false);
    }
  }, [opened]);

  const closed = useCallback(async () => {
    if (!wargameId) return;
    await api.delete("/api/staff/wargames/{wargame_id}/range/", { params: { wargame_id: wargameId }, signal: left.current.signal });
  }, [wargameId]);

  const close = useCallback(async () => {
    setBusy(true);
    setError(undefined);
    try {
      await closed();
      await reread();
    } catch (failed) {
      if (alive()) setError(failedAs(failed));
    } finally {
      if (alive()) setBusy(false);
    }
  }, [closed, reread]);

  const reopen = useCallback(async () => {
    setBusy(true);
    setError(undefined);
    try {
      await closed();
      await opened();
    } catch (failed) {
      if (alive()) setError(failedAs(failed));
    } finally {
      if (alive()) setBusy(false);
    }
  }, [closed, opened]);

  const ready = useCallback(async (): Promise<void> => {
    if (!wargameId) return;
    setWaiting(true);
    try {
      let held = await reread();
      if (held && rangeOpen(held) && held.outdated) {
        await closed();
        if (alive()) setRange(null);
        held = null;
      }
      if (!held || !rangeOpen(held)) held = await opened();
      if (!held) throw new ApiError(404, [{ path: "range", code: "not_found" }]);
      if (held.state === "building") {
        held = await waitUntil(() => readRange(wargameId, left.current.signal), (said) => said.state !== "building", {
          every: RANGE_BUILDING_EVERY_MS, within: RANGE_READY_WITHIN_MS, signal: left.current.signal, onRead: (said) => { if (alive()) setRange(said); },
        });
      }
      if (held.state !== "ready") throw notReady(held);
    } finally {
      if (alive()) setWaiting(false);
    }
  }, [wargameId, reread, closed, opened]);

  const send = useCallback(async (kind: TriedKind, entry: RequestEntry) => {
    if (!wargameId || trying) return;
    const key = tryKey(kind, entry.name);
    setTrying(key);
    setTries((was) => ({ ...was, [key]: { key } }));
    try {
      await ready();
      const answer = await api.post("/api/staff/wargames/{wargame_id}/range/try/", {
        params: { wargame_id: wargameId }, body: { kind, entry: triedEntry(entry) }, timeoutMs: TRY_TIMEOUT_MS, signal: left.current.signal,
      });
      if (alive()) setTries((was) => ({ ...was, [key]: { key, answer } }));
    } catch (failed) {
      if (alive()) setTries((was) => ({ ...was, [key]: { key, error: failedAs(failed) } }));
    } finally {
      if (alive()) {
        setTrying(null);
        reread().catch(() => undefined);
      }
    }
  }, [wargameId, trying, ready, reread]);

  const refresh = useCallback(() => {
    reread().catch(() => undefined);
  }, [reread]);

  return { range, error, busy, trying, tries, starting: opening || waiting, open, close, reopen, refresh, send };
}

export function useWargameCheck(wargameId: string | null, onFinished: () => void) {
  const [check, setCheck] = useState<WargameCheck | null>(null);
  const [error, setError] = useState<ApiError | undefined>(undefined);
  const [busy, setBusy] = useState(false);
  const finished = useRef(onFinished);
  finished.current = onFinished;
  const lastState = useRef<string | null>(null);
  const alive = useRef(true);
  useEffect(() => () => { alive.current = false; }, []);

  const reread = useCallback(async () => {
    if (!wargameId) return;
    try {
      const said = await api.get("/api/staff/wargames/{wargame_id}/check/", { params: { wargame_id: wargameId } });
      if (!alive.current) return;
      if (lastState.current === "running" && said.state !== "running") finished.current();
      lastState.current = said.state;
      setCheck(said);
      setError(undefined);
    } catch (failed) {
      if (alive.current && !(failed instanceof ApiError && failed.status === 404)) setError(failedAs(failed));
    }
  }, [wargameId]);

  useEffect(() => {
    setCheck(null);
    reread().catch(() => undefined);
  }, [reread]);

  const running = check?.state === "running";
  useEffect(() => {
    if (!running) return undefined;
    const timer = setInterval(() => void reread(), CHECK_EVERY_MS);
    return () => clearInterval(timer);
  }, [running, reread]);

  const start = useCallback(async () => {
    if (!wargameId) return;
    setBusy(true);
    setError(undefined);
    try {
      await api.post("/api/staff/wargames/{wargame_id}/check/", { params: { wargame_id: wargameId } });
      await reread();
    } catch (failed) {
      setError(failedAs(failed));
    } finally {
      setBusy(false);
    }
  }, [wargameId, reread]);

  return { check, error, busy, start, reload: reread };
}
