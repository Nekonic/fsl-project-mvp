import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, call, REQUEST_TIMEOUT_MS, waitUntil } from "./client";
import { follow, followReconnects, holdAllocation, HEARTBEAT_EVERY_MS, REOPEN_AFTER_MS, REOPEN_AT_MOST_MS } from "./follow";
import { FakeEventSource } from "../testing/fakeEventSource";

interface Answered {
  url: string;
  method: string;
}

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function answering(answer: (url: string, method: string) => Response) {
  const asked: Answered[] = [];
  const fetched = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    asked.push({ url, method });
    return answer(url, method);
  });
  vi.stubGlobal("fetch", fetched);
  return asked;
}

beforeEach(() => {
  document.cookie = "cr_csrf=token";
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("follow", () => {
  it("opens one event stream per round at its newest event, however many panes listen", () => {
    const stops = [follow(901, () => undefined, ["round.ended"]), follow(901, () => undefined)];
    expect(FakeEventSource.of(901).map((one) => one.url)).toEqual(["/api/rounds/901/events/stream/?tail=true"]);
    stops.forEach((stop) => stop());
    expect(FakeEventSource.of(901)[0]!.closed).toBe(true);
  });

  it("hands every event the stream sends to each listener as fresh, the moment it arrives", () => {
    const told: Array<[string[], boolean]> = [];
    const stop = follow(902, (events, backlog) => told.push([events.map((one) => one.kind), backlog]));
    const stream = FakeEventSource.live(902)!;
    stream.state(4);
    stream.send({ id: 5, kind: "rule.applied" });
    stream.send({ id: 6, kind: "round.ended" });
    expect(told).toEqual([[["rule.applied"], false], [["round.ended"], false]]);
    stop();
  });

  it("tells the readers to read their state again when the stream reconnects, not when it first opens", () => {
    let reread = 0;
    const stops = [follow(903, () => undefined), followReconnects(903, () => { reread += 1; })];
    const stream = FakeEventSource.live(903)!;
    stream.state(10);
    expect(reread).toBe(0);
    stream.drop();
    stream.state(12);
    expect(reread).toBe(1);
    stops.forEach((stop) => stop());
  });

  it("closes the stream for good once the platform says the round is settled", () => {
    const stop = follow(904, () => undefined);
    const stream = FakeEventSource.live(904)!;
    stream.state(20, true);
    expect(stream.closed).toBe(true);
    const again = follow(904, () => undefined);
    expect(FakeEventSource.of(904)).toHaveLength(1);
    stop();
    again();
  });
});

describe("follow when the stream is refused", () => {
  it("opens it again after the last event it heard, waiting twice as long after each refusal in a row, up to the limit", async () => {
    answering(() => json(503, { errors: [{ path: "", code: "unavailable" }] }));
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const stop = follow(933, () => undefined);
    FakeEventSource.live(933)!.state(7);
    FakeEventSource.live(933)!.send({ id: 8, kind: "rule.applied" });
    for (const wait of [REOPEN_AFTER_MS, REOPEN_AFTER_MS * 2, REOPEN_AFTER_MS * 4]) {
      FakeEventSource.live(933)!.fail();
      await vi.advanceTimersByTimeAsync(wait - 1);
      expect(FakeEventSource.live(933)).toBeUndefined();
      await vi.advanceTimersByTimeAsync(1);
      expect(FakeEventSource.live(933)!.url).toBe("/api/rounds/933/events/stream/?after=8");
    }
    expect(Math.min(REOPEN_AFTER_MS * 2 ** 10, REOPEN_AT_MOST_MS)).toBe(30_000);
    stop();
  });

  it("stops once the platform says the viewer may not read the round", async () => {
    const asked = answering(() => json(403, { errors: [{ path: "", code: "not_signed_in" }] }));
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const stop = follow(934, () => undefined);
    FakeEventSource.live(934)!.fail();
    await vi.advanceTimersByTimeAsync(REOPEN_AT_MOST_MS * 4);
    expect(asked.filter((one) => one.url.includes("/events/"))).toHaveLength(1);
    expect(FakeEventSource.of(934)).toHaveLength(1);
    stop();
  });
});

describe("holdAllocation", () => {
  it("beats while held, outlives a round's end and stops on the last release", async () => {
    vi.useFakeTimers();
    const asked = answering(() => json(200, { expires_at: "2026-01-01T00:30:00Z" }));
    const first = holdAllocation(77);
    const second = holdAllocation(5, 77);
    await vi.advanceTimersByTimeAsync(0);
    expect(asked.length).toBe(1);
    first();
    first();
    await vi.advanceTimersByTimeAsync(HEARTBEAT_EVERY_MS);
    expect(asked.length).toBe(2);
    second();
    await vi.advanceTimersByTimeAsync(HEARTBEAT_EVERY_MS * 3);
    expect(asked.length).toBe(2);
    expect(asked.every((one) => one.url === "/api/allocations/77/heartbeat/" && one.method === "POST")).toBe(true);
  });

  it("stops beating once the allocation is closed", async () => {
    vi.useFakeTimers();
    const asked = answering(() => json(409, { errors: [{ path: "", code: "allocation_closed" }] }));
    holdAllocation(78);
    await vi.advanceTimersByTimeAsync(HEARTBEAT_EVERY_MS * 3);
    expect(asked.length).toBe(1);
  });
});

describe("client", () => {
  it("renews the CSRF cookie once and repeats the write", async () => {
    let writes = 0;
    const asked = answering((url) => {
      if (url === "/api/auth/csrf/") return json(200, { ok: true });
      writes += 1;
      return writes === 1 ? json(403, { errors: [{ path: "", code: "csrf_failed" }] }) : json(200, { expires_at: "x" });
    });
    await call("post", "/api/allocations/{allocation_id}/heartbeat/", { params: { allocation_id: 3 } });
    expect(asked.map((one) => one.url)).toEqual(["/api/allocations/3/heartbeat/", "/api/auth/csrf/", "/api/allocations/3/heartbeat/"]);
  });

  it("names the code an attack route refuses with", async () => {
    answering(() => json(409, { errors: [{ path: "", code: "origins_spent" }] }));
    const failed = await call("post", "/api/rounds/{round_id}/attack/origins/next/", { params: { round_id: 4 } }).catch((error: unknown) => error);
    expect(failed).toBeInstanceOf(ApiError);
    expect((failed as ApiError).code).toBe("origins_spent");
  });

  it("gives up on a call at the request timeout", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    vi.stubGlobal("fetch", vi.fn((_: RequestInfo | URL, init?: RequestInit) => new Promise<Response>((_resolve, reject) => {
      init?.signal?.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")));
    })));
    const ordinary = call("get", "/api/rounds/{round_id}/score/", { params: { round_id: 1 } }).catch((error: unknown) => error);
    await vi.advanceTimersByTimeAsync(REQUEST_TIMEOUT_MS + 1);
    expect(((await ordinary) as ApiError).code).toBe("timeout");
  });

  it("stops waiting when the wait is aborted between reads", async () => {
    vi.useFakeTimers();
    const abort = new AbortController();
    let reads = 0;
    const waiting = waitUntil(async () => {
      reads += 1;
      return false;
    }, (done) => done, { every: 1_000, signal: abort.signal }).catch((error: unknown) => error);
    await vi.advanceTimersByTimeAsync(0);
    abort.abort();
    await vi.advanceTimersByTimeAsync(10_000);
    expect(((await waiting) as DOMException).name).toBe("AbortError");
    expect(reads).toBe(1);
  });
});
