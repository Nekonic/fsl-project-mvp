import type { RoundEvent } from "../api/follow";

export class FakeEventSource extends EventTarget {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSED = 2;
  static opened: FakeEventSource[] = [];

  readonly CONNECTING = 0;
  readonly OPEN = 1;
  readonly CLOSED = 2;
  readonly url: string;
  readonly withCredentials = false;
  readyState = FakeEventSource.CONNECTING;
  onopen: ((event: Event) => void) | null = null;
  onmessage: ((event: MessageEvent<string>) => void) | null = null;
  onerror: ((event: Event) => void) | null = null;

  constructor(url: string | URL) {
    super();
    this.url = String(url);
    FakeEventSource.opened.push(this);
  }

  close(): void {
    this.readyState = FakeEventSource.CLOSED;
  }

  get closed(): boolean {
    return this.readyState === FakeEventSource.CLOSED;
  }

  state(next: number, settled = false): void {
    this.readyState = FakeEventSource.OPEN;
    this.dispatchEvent(new MessageEvent("state", { data: JSON.stringify({ next, judged: settled, settled }) }));
  }

  said(state: object): void {
    if (this.closed) return;
    this.readyState = FakeEventSource.OPEN;
    this.dispatchEvent(new MessageEvent("state", { data: JSON.stringify(state) }));
  }

  send(event: Pick<RoundEvent, "id" | "kind"> & Partial<RoundEvent>): void {
    const whole = { at: new Date().toISOString(), player_side: null, body: {}, ...event };
    this.onmessage?.(new MessageEvent("message", { data: JSON.stringify(whole), lastEventId: String(event.id) }));
  }

  drop(): void {
    this.readyState = FakeEventSource.CONNECTING;
    this.onerror?.(new Event("error"));
  }

  fail(): void {
    this.readyState = FakeEventSource.CLOSED;
    this.onerror?.(new Event("error"));
  }

  static of(round: number): FakeEventSource[] {
    return FakeEventSource.opened.filter((one) => one.url.startsWith(`/api/rounds/${round}/events/stream/`));
  }

  static live(round: number): FakeEventSource | undefined {
    return FakeEventSource.of(round).filter((one) => !one.closed).at(-1);
  }

  static at(path: string): FakeEventSource[] {
    return FakeEventSource.opened.filter((one) => one.url === path);
  }

  static liveAt(path: string): FakeEventSource | undefined {
    return FakeEventSource.at(path).filter((one) => !one.closed).at(-1);
  }
}

export function allocationStream(allocation: number): string {
  return `/api/allocations/${allocation}/stream/`;
}

export function sayOn(path: string, state: object): void {
  const source = FakeEventSource.liveAt(path);
  if (!source) throw new Error(`no event stream at ${path} is open`);
  source.said(state);
}

export function sendToRound(round: number, ...events: Array<Pick<RoundEvent, "id" | "kind"> & Partial<RoundEvent>>): void {
  const source = FakeEventSource.live(round);
  if (!source) throw new Error(`no event stream of round ${round} is open`);
  events.forEach((event) => source.send(event));
}
