import { api, ApiError, type Schemas } from "./client";

export type RoundEvent = Schemas["Event"];
export type EventListener = (events: RoundEvent[], backlog: boolean) => void;

export const FOLLOW_EVERY_MS = 3_000;
export const FOLLOW_AT_MOST_EVERY_MS = 2_000;
export const FOLLOW_AFTER_END_EVERY_MS = 10_000;
export const FOLLOW_BEFORE_START_EVERY_MS = 1_000;
const ROUND_CLOSING = ["round.ended", "round.judged"];
export const FOLLOW_BACKOFF_LIMIT_MS = 30_000;
export const FOLLOW_PAGES_PER_READ = 25;
export const HEARTBEAT_EVERY_MS = 60_000;
const STOPPING = new Set(["unknown_round", "not_a_player", "not_signed_in"]);
const ALLOCATION_GONE = new Set(["allocation_closed", "unknown_allocation", "not_operator", "not_a_player", "not_signed_in"]);

const lastPollAt = new Map<number, number>();
const awaitingStart = new Map<number, number>();

class Follower {
  readonly round: number;
  private cursor: number | undefined;
  private listeners = new Map<EventListener, { kinds: string[] | null; replay: boolean }>();
  private seen: RoundEvent[] = [];
  private caughtUp = false;
  private pollTimer: ReturnType<typeof setTimeout> | null = null;
  private failures = 0;
  private ended = false;
  private judged = false;
  private running = false;
  private polling = false;
  private askedAgain = false;

  constructor(round: number) {
    this.round = round;
  }

  subscribe(listener: EventListener, replay: boolean, kinds: string[] | null): () => void {
    this.listeners.set(listener, { kinds: kinds && kinds.length ? kinds : null, replay });
    if (replay && this.seen.length) listener(this.seen, true);
    this.start();
    return () => {
      this.listeners.delete(listener);
      if (!this.listeners.size) this.stop();
    };
  }

  settle(): void {
    this.judged = true;
    if (this.pollTimer) clearTimeout(this.pollTimer);
    this.pollTimer = null;
    this.running = false;
  }

  private start(): void {
    if (settledRounds.has(this.round)) this.judged = true;
    if (this.running || this.judged) return;
    this.running = true;
    if (this.polling) {
      this.askedAgain = true;
      return;
    }
    this.next(0);
  }

  private wanted(onlyReplaying = false): string | undefined {
    const kinds = new Set<string>();
    for (const asked of this.listeners.values()) {
      if (onlyReplaying && !asked.replay) continue;
      if (asked.kinds === null) return undefined;
      asked.kinds.forEach((kind) => kinds.add(kind));
    }
    ROUND_CLOSING.forEach((kind) => kinds.add(kind));
    return [...kinds].sort().join(",");
  }

  private replaying(): boolean {
    return [...this.listeners.values()].some((asked) => asked.replay);
  }

  private stop(): void {
    this.running = false;
    if (this.pollTimer) clearTimeout(this.pollTimer);
    this.pollTimer = null;
    if (!this.polling) this.forget();
  }

  private forget(): void {
    if (!this.running && !this.listeners.size && followers.get(this.round) === this) followers.delete(this.round);
  }

  private beforeStart(): boolean {
    return awaitingStart.has(this.round) && !this.ended;
  }

  private next(delay: number): void {
    if (!this.running || this.judged) return;
    if (this.pollTimer) clearTimeout(this.pollTimer);
    const sinceLast = Date.now() - (lastPollAt.get(this.round) ?? 0);
    const spacing = this.beforeStart() ? FOLLOW_BEFORE_START_EVERY_MS : FOLLOW_AT_MOST_EVERY_MS;
    this.pollTimer = setTimeout(() => void this.poll(), Math.max(delay, spacing - sinceLast));
  }

  now(): void {
    if (!this.running || this.judged) return;
    if (this.polling) {
      this.askedAgain = true;
      return;
    }
    this.next(0);
  }

  private nextAfterPoll(delay: number): void {
    this.polling = false;
    const again = this.askedAgain;
    this.askedAgain = false;
    if (!this.running) {
      this.forget();
      return;
    }
    this.next(again ? 0 : delay);
  }

  private async readBacklog(): Promise<{ fresh: RoundEvent[]; drained: boolean }> {
    const fresh: RoundEvent[] = [];
    const first = this.cursor === undefined;
    if (first && !this.replaying()) {
      const said = await api.get("/api/rounds/{round_id}/events/", { params: { round_id: this.round }, query: { tail: true } });
      this.cursor = said.next;
      if (said.judged) this.judged = true;
      return { fresh, drained: true };
    }
    const kinds = this.wanted(first);
    for (let page = 0; page < FOLLOW_PAGES_PER_READ && this.running; page += 1) {
      const said = await api.get("/api/rounds/{round_id}/events/", {
        params: { round_id: this.round },
        query: { ...(this.cursor === undefined ? {} : { after: this.cursor }), kinds: this.cursor === undefined || first ? kinds : this.wanted() },
      });
      this.cursor = said.next;
      if (said.judged) this.judged = true;
      fresh.push(...said.events);
      if (!said.events.length || said.more === false) return { fresh, drained: true };
    }
    return { fresh, drained: false };
  }

  private async poll(): Promise<void> {
    this.polling = true;
    lastPollAt.set(this.round, Date.now());
    try {
      const { fresh, drained } = await this.readBacklog();
      this.failures = 0;
      const backlog = !this.caughtUp;
      if (drained) this.caughtUp = true;
      if (fresh.length && this.running) {
        this.seen = [...this.seen, ...fresh];
        if (fresh.some((event) => event.kind === "round.ended")) this.ended = true;
        if (fresh.some((event) => event.kind === "round.judged")) this.judged = true;
        [...this.listeners.keys()].forEach((listener) => listener(fresh, backlog));
      }
      this.nextAfterPoll(this.ended ? FOLLOW_AFTER_END_EVERY_MS : this.beforeStart() ? FOLLOW_BEFORE_START_EVERY_MS : FOLLOW_EVERY_MS);
    } catch (error) {
      if (error instanceof ApiError && error.errors.some((one) => STOPPING.has(one.code))) {
        this.polling = false;
        this.stop();
        if (followers.get(this.round) === this) followers.delete(this.round);
        return;
      }
      this.failures += 1;
      this.nextAfterPoll(Math.min(FOLLOW_EVERY_MS * 2 ** this.failures, FOLLOW_BACKOFF_LIMIT_MS));
    }
  }
}

const followers = new Map<number, Follower>();
const settledRounds = new Set<number>();

export function settleRound(round: number): void {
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

export function followNow(round: number): void {
  followers.get(round)?.now();
}

export function followUntilStarted(round: number): () => void {
  awaitingStart.set(round, (awaitingStart.get(round) ?? 0) + 1);
  followers.get(round)?.now();
  let released = false;
  return () => {
    if (released) return;
    released = true;
    const left = (awaitingStart.get(round) ?? 1) - 1;
    if (left > 0) awaitingStart.set(round, left);
    else awaitingStart.delete(round);
  };
}

export function follow(round: number, listener: EventListener, replay = false, kinds: string[] | null = null): () => void {
  return followerOf(round).subscribe(listener, replay, kinds);
}

interface HeldAllocation {
  holders: number;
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
  api.post("/api/allocations/{allocation_id}/heartbeat/", { params: { allocation_id: allocation } }).catch((error: unknown) => {
    if (allocationGone(error)) dropAllocation(allocation);
  });
}

function nothingHeld(): void {
  return undefined;
}

export function holdAllocation(allocation: number | null | undefined): () => void;
export function holdAllocation(round: number | null | undefined, allocation: number | null | undefined): () => void;
export function holdAllocation(...given: Array<number | null | undefined>): () => void {
  const allocation = given[given.length - 1];
  if (!allocation) return nothingHeld;
  let held = heldAllocations.get(allocation);
  if (held) {
    held.holders += 1;
  } else {
    held = { holders: 1, timer: setInterval(() => beat(allocation), HEARTBEAT_EVERY_MS) };
    heldAllocations.set(allocation, held);
    beat(allocation);
  }
  const mine = held;
  let released = false;
  return () => {
    if (released || heldAllocations.get(allocation) !== mine) return;
    released = true;
    mine.holders -= 1;
    if (mine.holders <= 0) dropAllocation(allocation);
  };
}
