import { api, ApiError, urlOf, type Schemas } from "./client";
import type { paths } from "./schema";
import { watch } from "./watch";

export type RoundEvent = Schemas["Event"];
export type EventListener = (events: RoundEvent[]) => void;
export type ReconnectListener = () => void;

export const STREAM_PATH = "/api/rounds/{round_id}/events/stream/" satisfies keyof paths;
export const READS_PATH = "/api/rounds/{round_id}/events/" satisfies keyof paths;
export const HEARTBEAT_EVERY_MS = 60_000;
const STOPPING = new Set(["unknown_round", "not_a_player", "not_signed_in"]);
const ALLOCATION_GONE = new Set(["allocation_closed", "unknown_allocation", "not_operator", "not_a_player", "not_signed_in"]);

interface StreamState {
  next: number;
  settled: boolean;
}

interface Follower {
  listeners: Set<EventListener>;
  reconnects: Set<ReconnectListener>;
  stop: () => void;
}

const followers = new Map<number, Follower>();
const settledRounds = new Set<number>();

export function forgetFollowing(): void {
  followers.forEach((follower) => follower.stop());
  followers.clear();
  settledRounds.clear();
  heldAllocations.forEach((held) => clearInterval(held.timer));
  heldAllocations.clear();
}

function stopsTheFollower(error: unknown): boolean {
  return error instanceof ApiError && error.errors.some((one) => STOPPING.has(one.code));
}

function streamOf(round: number, follower: Follower): () => void {
  let cursor: number | undefined;
  let opened = false;
  return watch<StreamState>({
    url: () => urlOf(STREAM_PATH, { round_id: round }, cursor === undefined ? { tail: true } : { after: cursor }),
    probe: () => api.get(READS_PATH, { params: { round_id: round }, query: { tail: true } }),
    gone: stopsTheFollower,
    onGone: () => {
      followers.delete(round);
      [...follower.reconnects].forEach((listener) => listener());
    },
    settled: (state) => state.settled,
    onState: (state) => {
      cursor = state.next;
      if (state.settled) settledRounds.add(round);
      if (opened) [...follower.reconnects].forEach((listener) => listener());
      opened = true;
    },
    onMessage: (data) => {
      const event = JSON.parse(data) as RoundEvent;
      cursor = event.id;
      [...follower.listeners].forEach((listener) => listener([event]));
    },
  });
}

function followerOf(round: number): Follower {
  const found = followers.get(round);
  if (found) return found;
  const made: Follower = { listeners: new Set(), reconnects: new Set(), stop: () => undefined };
  followers.set(round, made);
  if (!settledRounds.has(round)) made.stop = streamOf(round, made);
  return made;
}

function leaves(round: number, follower: Follower): void {
  if (follower.listeners.size || follower.reconnects.size) return;
  follower.stop();
  if (followers.get(round) === follower) followers.delete(round);
}

export function follow(round: number, listener: EventListener): () => void {
  const follower = followerOf(round);
  follower.listeners.add(listener);
  return () => {
    follower.listeners.delete(listener);
    leaves(round, follower);
  };
}

export function followReconnects(round: number, listener: ReconnectListener): () => void {
  const follower = followerOf(round);
  follower.reconnects.add(listener);
  return () => {
    follower.reconnects.delete(listener);
    leaves(round, follower);
  };
}

type HeldListener = (expiresAt: string) => void;

interface HeldAllocation {
  holders: number;
  told: Set<HeldListener>;
  gone: Set<() => void>;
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
      if (!allocationGone(error)) return;
      const gone = heldAllocations.get(allocation)?.gone;
      dropAllocation(allocation);
      gone?.forEach((listener) => listener());
    },
  );
}

function nothingHeld(): void {
  return undefined;
}

export function holdAllocation(allocation: number | null | undefined, listener?: HeldListener, onGone?: () => void): () => void {
  if (!allocation) return nothingHeld;
  let held = heldAllocations.get(allocation);
  if (held) {
    held.holders += 1;
  } else {
    held = { holders: 1, told: new Set(), gone: new Set(), timer: setInterval(() => beat(allocation), HEARTBEAT_EVERY_MS) };
    heldAllocations.set(allocation, held);
    beat(allocation);
  }
  const mine = held;
  if (listener) mine.told.add(listener);
  if (onGone) mine.gone.add(onGone);
  let released = false;
  return () => {
    if (released || heldAllocations.get(allocation) !== mine) return;
    released = true;
    if (listener) mine.told.delete(listener);
    if (onGone) mine.gone.delete(onGone);
    mine.holders -= 1;
    if (mine.holders <= 0) dropAllocation(allocation);
  };
}
