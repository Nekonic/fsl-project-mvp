import { api, ApiError, urlOf, type Schemas } from "./client";
import type { paths } from "./schema";

export type RoundEvent = Schemas["Event"];
export type EventListener = (events: RoundEvent[], backlog: boolean) => void;
export type ReconnectListener = () => void;

export const STREAM_PATH = "/api/rounds/{round_id}/events/stream/" satisfies keyof paths;
export const READS_PATH = "/api/rounds/{round_id}/events/" satisfies keyof paths;
export const REOPEN_AFTER_MS = 3_000;
export const REOPEN_AT_MOST_MS = 30_000;
export const HEARTBEAT_EVERY_MS = 60_000;
const STOPPING = new Set(["unknown_round", "not_a_player", "not_signed_in"]);
const ALLOCATION_GONE = new Set(["allocation_closed", "unknown_allocation", "not_operator", "not_a_player", "not_signed_in"]);

interface StreamState {
  next: number;
  judged: boolean;
  settled: boolean;
}

function stopsTheFollower(error: unknown): boolean {
  return error instanceof ApiError && error.errors.some((one) => STOPPING.has(one.code));
}

class Follower {
  readonly round: number;
  private source: EventSource | null = null;
  private listeners = new Map<EventListener, string[] | null>();
  private reconnects = new Set<ReconnectListener>();
  private cursor: number | undefined;
  private opened = false;
  private done = false;
  private failures = 0;
  private reopening: ReturnType<typeof setTimeout> | null = null;

  constructor(round: number) {
    this.round = round;
  }

  subscribe(listener: EventListener, kinds: string[] | null): () => void {
    this.listeners.set(listener, kinds && kinds.length ? kinds : null);
    this.open();
    return () => {
      this.listeners.delete(listener);
      this.closeWhenUnheard();
    };
  }

  onReconnect(listener: ReconnectListener): () => void {
    this.reconnects.add(listener);
    this.open();
    return () => {
      this.reconnects.delete(listener);
      this.closeWhenUnheard();
    };
  }

  settle(): void {
    this.done = true;
    this.close();
  }

  private heardBy(): boolean {
    return this.listeners.size > 0 || this.reconnects.size > 0;
  }

  private open(): void {
    if (settledRounds.has(this.round)) this.done = true;
    if (this.done || this.source || this.reopening) return;
    const query = this.cursor === undefined ? { tail: true } : { after: this.cursor };
    const source = new EventSource(urlOf(STREAM_PATH, { round_id: this.round }, query));
    this.source = source;
    source.addEventListener("state", (message) => this.stated(JSON.parse((message as MessageEvent<string>).data) as StreamState));
    source.onmessage = (message) => this.heard(JSON.parse(message.data) as RoundEvent);
    source.onerror = () => {
      if (source.readyState === EventSource.CLOSED) this.lost(source);
    };
  }

  private stated(state: StreamState): void {
    this.cursor = state.next;
    this.failures = 0;
    if (this.opened) [...this.reconnects].forEach((listener) => listener());
    this.opened = true;
    if (state.settled) settleRound(this.round);
  }

  private heard(event: RoundEvent): void {
    this.cursor = event.id;
    [...this.listeners.keys()].forEach((listener) => listener([event], false));
  }

  private lost(source: EventSource): void {
    if (this.source !== source) return;
    source.close();
    this.source = null;
    if (this.done || !this.heardBy()) return;
    this.failures += 1;
    const wait = Math.min(REOPEN_AFTER_MS * 2 ** (this.failures - 1), REOPEN_AT_MOST_MS);
    this.reopening = setTimeout(() => void this.reopen(), wait);
  }

  private async reopen(): Promise<void> {
    try {
      await api.get(READS_PATH, { params: { round_id: this.round }, query: { tail: true } });
    } catch (error) {
      if (stopsTheFollower(error)) {
        this.done = true;
        this.reopening = null;
        this.closeWhenUnheard(true);
        return;
      }
    }
    this.reopening = null;
    if (this.heardBy()) this.open();
  }

  close(): void {
    this.source?.close();
    this.source = null;
    if (this.reopening) clearTimeout(this.reopening);
    this.reopening = null;
  }

  private closeWhenUnheard(always = false): void {
    if (!always && this.heardBy()) return;
    this.close();
    if (followers.get(this.round) === this) followers.delete(this.round);
  }
}

const followers = new Map<number, Follower>();
const settledRounds = new Set<number>();

export function forgetFollowing(): void {
  followers.forEach((follower) => follower.close());
  followers.clear();
  settledRounds.clear();
  heldAllocations.forEach((held) => clearInterval(held.timer));
  heldAllocations.clear();
}

function settleRound(round: number): void {
  settledRounds.add(round);
  followers.get(round)?.settle();
}

function followerOf(round: number): Follower {
  let found = followers.get(round);
  if (!found) {
    found = new Follower(round);
    followers.set(round, found);
  }
  return found;
}

export function follow(round: number, listener: EventListener, kinds: string[] | null = null): () => void {
  return followerOf(round).subscribe(listener, kinds);
}

export function followReconnects(round: number, listener: ReconnectListener): () => void {
  return followerOf(round).onReconnect(listener);
}

type HeldListener = (expiresAt: string) => void;

interface HeldAllocation {
  holders: number;
  told: Set<HeldListener>;
  timer: ReturnType<typeof setInterval>;
}

const heldAllocations = new Map<number, HeldAllocation>();

function dropAllocation(allocation: number): void {
  const held = heldAllocations.get(allocation);
  if (!held) return;
  clearInterval(held.timer);
  heldAllocations.delete(allocation);
}

function allocationGone(error: unknown): boolean {
  if (!(error instanceof ApiError)) return false;
  return error.errors.some((one) => ALLOCATION_GONE.has(one.code)) || (error.status >= 400 && error.status < 500 && error.status !== 429);
}

function beat(allocation: number): void {
  api.post("/api/allocations/{allocation_id}/heartbeat/", { params: { allocation_id: allocation } }).then(
    (said) => heldAllocations.get(allocation)?.told.forEach((listener) => listener(said.expires_at)),
    (error: unknown) => {
      if (allocationGone(error)) dropAllocation(allocation);
    },
  );
}

function nothingHeld(): void {
  return undefined;
}

export function holdAllocation(allocation: number | null | undefined, listener?: HeldListener): () => void {
  if (!allocation) return nothingHeld;
  let held = heldAllocations.get(allocation);
  if (held) {
    held.holders += 1;
  } else {
    held = { holders: 1, told: new Set(), timer: setInterval(() => beat(allocation), HEARTBEAT_EVERY_MS) };
    heldAllocations.set(allocation, held);
    beat(allocation);
  }
  const mine = held;
  if (listener) mine.told.add(listener);
  let released = false;
  return () => {
    if (released || heldAllocations.get(allocation) !== mine) return;
    released = true;
    if (listener) mine.told.delete(listener);
    mine.holders -= 1;
    if (mine.holders <= 0) dropAllocation(allocation);
  };
}
