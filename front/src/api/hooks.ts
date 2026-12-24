import { createContext } from "preact";
import { useCallback, useContext, useEffect, useRef, useState } from "preact/hooks";
import { ApiError, call, type CallInit, type Method, type Ok, type PathsWith, type Schemas } from "./client";
import { follow, followReconnects, type RoundEvent } from "./follow";
import { serverNow } from "./serverClock";

export interface Resource<T> {
  data: T | undefined;
  error: ApiError | undefined;
  loading: boolean;
  reload: () => void;
  setData: (data: T) => void;
}

export interface Following {
  round: number;
  kinds: string[];
}

export interface ResourceOptions {
  refreshOn?: Following;
}

export function refusesTheViewer(error: ApiError): boolean {
  return error.status >= 400 && error.status < 500 && error.status !== 429;
}

function asApiError(error: unknown): ApiError | undefined {
  if (error instanceof DOMException && error.name === "AbortError") return undefined;
  if (error instanceof ApiError) return error;
  return new ApiError(0, [{ path: "", code: "network" }]);
}

export function useEvents(round: number | null | undefined, kinds: string[] | null, onEvents: (events: RoundEvent[]) => void): void {
  const handler = useRef(onEvents);
  handler.current = onEvents;
  const wanted = kinds ? kinds.join(",") : "";
  useEffect(() => {
    if (!round) return undefined;
    const only = wanted ? new Set(wanted.split(",")) : null;
    return follow(round, (events) => {
      const matching = only ? events.filter((event) => only.has(event.kind)) : events;
      if (matching.length) handler.current(matching);
    });
  }, [round, wanted]);
}

export function useReconnects(round: number | null | undefined, onReconnect: () => void): void {
  const handler = useRef(onReconnect);
  handler.current = onReconnect;
  useEffect(() => (round ? followReconnects(round, () => handler.current()) : undefined), [round]);
}

export const EVENT_BEFORE_READ_MARGIN_MS = 2_000;

export function happenedAfter(events: RoundEvent[], readSentAt: number): boolean {
  return events.some((event) => {
    const at = Date.parse(String(event.at ?? ""));
    return Number.isNaN(at) || at > readSentAt - EVENT_BEFORE_READ_MARGIN_MS;
  });
}

export function useEventCount(following: Following | undefined, readSentAt: { current: number } = { current: 0 }): number {
  const [count, setCount] = useState(0);
  useEvents(following?.round, following?.kinds ?? [], (events) => {
    if (happenedAfter(events, readSentAt.current)) setCount((was) => was + 1);
  });
  useReconnects(following?.round, () => setCount((was) => was + 1));
  return following ? count : 0;
}

interface SharedRead {
  said: Promise<unknown>;
  abort: AbortController;
  holders: number;
  answered: boolean;
}

const readsThisPass = new Map<string, SharedRead>();
const readsOut = new Map<string, SharedRead>();
const readsAhead = new Map<string, { said: Promise<unknown>; at: number }>();
export const READ_AHEAD_KEPT_MS = 10_000;

function resourceKey(path: string, init: { params?: unknown; query?: unknown }): string {
  return JSON.stringify({ path, params: init.params, query: init.query });
}

export function readAhead<P extends PathsWith<"get">>(path: P, init: CallInit<P, "get">): void {
  const key = resourceKey(path, init);
  const held = readsAhead.get(key);
  if (held && performance.now() - held.at < READ_AHEAD_KEPT_MS) return;
  const said = call("get", path, init);
  const made = { said, at: performance.now() };
  readsAhead.set(key, made);
  said.catch((failed) => {
    const answered = failed instanceof ApiError && refusesTheViewer(failed);
    if (!answered && readsAhead.get(key) === made) readsAhead.delete(key);
  });
}

function takenAhead(key: string): Promise<unknown> | undefined {
  const held = readsAhead.get(key);
  readsAhead.delete(key);
  return held && performance.now() - held.at < READ_AHEAD_KEPT_MS ? held.said : undefined;
}

function sharedRead(key: string, read: (signal: AbortSignal) => Promise<unknown>, signal: AbortSignal, firstRead: boolean): Promise<unknown> {
  const thisPass = readsThisPass.get(key);
  let shared = thisPass && (firstRead || !thisPass.answered) ? thisPass : firstRead ? readsOut.get(key) : undefined;
  if (!shared) {
    const abort = new AbortController();
    const made: SharedRead = { said: takenAhead(key) ?? read(abort.signal), abort, holders: 0, answered: false };
    readsThisPass.set(key, made);
    readsOut.set(key, made);
    setTimeout(() => {
      if (readsThisPass.get(key) === made) readsThisPass.delete(key);
    }, 0);
    const answered = () => {
      made.answered = true;
      if (readsOut.get(key) === made) readsOut.delete(key);
    };
    made.said.then(answered, answered);
    shared = made;
  }
  const mine = shared;
  mine.holders += 1;
  signal.addEventListener("abort", () => {
    mine.holders -= 1;
    if (mine.holders > 0) return;
    mine.abort.abort();
    if (readsThisPass.get(key) === mine) readsThisPass.delete(key);
    if (readsOut.get(key) === mine) readsOut.delete(key);
  }, { once: true });
  return mine.said;
}

type Answered = (said: unknown, asked: number) => void;

const answeredReaders = new Map<string, Set<Answered>>();
let readsAsked = 0;

export function forgetReads(): void {
  readsThisPass.clear();
  readsOut.clear();
  readsAhead.clear();
  answeredReaders.clear();
  readsAsked = 0;
}

function tellReaders(key: string, said: unknown, asked: number): void {
  answeredReaders.get(key)?.forEach((reader) => reader(said, asked));
}

function useNewestAnswer(key: string | null, take: (said: unknown) => void): { current: number } {
  const newest = useRef(0);
  const taking = useRef(take);
  taking.current = take;
  useEffect(() => {
    if (key === null) return undefined;
    const reader: Answered = (said, asked) => {
      if (asked <= newest.current) return;
      newest.current = asked;
      taking.current(said);
    };
    const readers = answeredReaders.get(key) ?? new Set<Answered>();
    answeredReaders.set(key, readers);
    readers.add(reader);
    return () => {
      readers.delete(reader);
      if (!readers.size) answeredReaders.delete(key);
    };
  }, [key]);
  return newest;
}

export function useResource<P extends PathsWith<"get">>(path: P, init: CallInit<P, "get"> | null, options: ResourceOptions = {}): Resource<Ok<P, "get">> {
  const [data, setData] = useState<Ok<P, "get"> | undefined>(undefined);
  const [error, setError] = useState<ApiError | undefined>(undefined);
  const [loading, setLoading] = useState(init !== null);
  const [asked, setAsked] = useState(0);
  const readSentAt = useRef(0);
  const changed = useEventCount(options.refreshOn, readSentAt);
  const key = init === null ? null : resourceKey(path, init);
  const latest = useRef(init);
  latest.current = init;
  const newest = useNewestAnswer(key, (said) => {
    setData(said as Ok<P, "get">);
    setError(undefined);
  });

  useEffect(() => {
    if (key === null || latest.current === null) {
      setLoading(false);
      return undefined;
    }
    const abort = new AbortController();
    setLoading(true);
    const asking = latest.current;
    readSentAt.current = serverNow();
    readsAsked += 1;
    const order = readsAsked;
    sharedRead(key, (signal) => call("get", path, { ...asking, signal }), abort.signal, asked === 0 && changed === 0)
      .then((said) => {
        if (abort.signal.aborted) return;
        if (order > newest.current) {
          newest.current = order;
          setData(said as Ok<P, "get">);
          setError(undefined);
        }
        tellReaders(key, said, order);
      })
      .catch((failed: unknown) => {
        const shown = asApiError(failed);
        if (!shown || abort.signal.aborted) return;
        setError(shown);
        if (refusesTheViewer(shown)) setData(undefined);
      })
      .finally(() => {
        if (!abort.signal.aborted) setLoading(false);
      });
    return () => abort.abort();
  }, [key, asked, changed]);

  const reload = useCallback(() => setAsked((was) => was + 1), []);
  return { data, error, loading, reload, setData };
}

export interface Action<M extends Method, P extends PathsWith<M>> {
  run: (init?: CallInit<P, M>) => Promise<Ok<P, M> | undefined>;
  busy: boolean;
  error: ApiError | undefined;
  data: Ok<P, M> | undefined;
  reset: () => void;
}

export function useAction<M extends Exclude<Method, "get">, P extends PathsWith<M>>(method: M, path: P): Action<M, P> {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | undefined>(undefined);
  const [data, setData] = useState<Ok<P, M> | undefined>(undefined);
  const run = useCallback(
    async (init?: CallInit<P, M>) => {
      setBusy(true);
      setError(undefined);
      try {
        const said = await call(method, path, init);
        setData(said);
        return said;
      } catch (failed) {
        setError(asApiError(failed));
        return undefined;
      } finally {
        setBusy(false);
      }
    },
    [method, path],
  );
  const reset = useCallback(() => {
    setError(undefined);
    setData(undefined);
  }, []);
  return { run, busy, error, data, reset };
}

export type Me = Schemas["Me"];
export interface Session {
  me: Me | undefined;
  loading: boolean;
  unreachable?: boolean;
  reload: () => void;
  signedIn: (me: Me) => void;
}

export const SessionContext = createContext<Session>({ me: undefined, loading: true, reload: () => undefined, signedIn: () => undefined });

export function useSession(): Session {
  return useContext(SessionContext);
}

export interface RowAction<Id, M extends Exclude<Method, "get">, P extends PathsWith<M>> {
  run: (id: Id, init?: CallInit<P, M>) => Promise<{ ok: boolean; data?: Ok<P, M> }>;
  busyFor: (id: Id) => boolean;
  errorFor: (id: Id) => ApiError | undefined;
}

export function useRowAction<Id, M extends Exclude<Method, "get">, P extends PathsWith<M>>(method: M, path: P): RowAction<Id, M, P> {
  const [busy, setBusy] = useState<Id | undefined>(undefined);
  const [failed, setFailed] = useState<{ id: Id; error: ApiError } | undefined>(undefined);
  return {
    run: async (id, init) => {
      setBusy(id);
      setFailed(undefined);
      try {
        return { ok: true, data: await call(method, path, init) };
      } catch (error) {
        setFailed({ id, error: error instanceof ApiError ? error : new ApiError(0, [{ path: "", code: "network" }]) });
        return { ok: false };
      } finally {
        setBusy(undefined);
      }
    },
    busyFor: (id) => busy === id,
    errorFor: (id) => (failed && failed.id === id ? failed.error : undefined),
  };
}
