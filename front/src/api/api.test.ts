import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, call, REQUEST_TIMEOUT_MS, waitUntil } from "./client";
import { follow, FOLLOW_AFTER_END_EVERY_MS, FOLLOW_AT_MOST_EVERY_MS, FOLLOW_BACKOFF_LIMIT_MS, FOLLOW_EVERY_MS, followNow, holdAllocation, HEARTBEAT_EVERY_MS } from "./follow";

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

function eventsAfter(cursor: number, upTo: number, size: number) {
  const events = [];
  for (let id = cursor + 1; id <= Math.min(upTo, cursor + size); id += 1) {
    events.push({ id, kind: "alert.seen", at: "2026-01-01T00:00:00Z", player_side: "defence", body: {} });
  }
  return { events, next: events.length ? events[events.length - 1]!.id : cursor };
}

beforeEach(() => {
  document.cookie = "cr_csrf=token";
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("follow", () => {
  it("reads the whole backlog before telling listeners, once", async () => {
    const asked = answering((url) => {
      const after = Number(new URL(url, "http://localhost").searchParams.get("after") ?? 0);
      return json(200, eventsAfter(after, 450, 200));
    });
    const batches: number[] = [];
    const stop = follow(901, (events) => batches.push(events.length), true);
    await vi.waitFor(() => expect(batches).toEqual([450]));
    expect(asked.filter((one) => one.url.includes("/events/")).length).toBe(4);
    stop();
  });

  it("marks the events already there when it starts as backlog and later ones as fresh", async () => {
    let upTo = 3;
    answering((url) => {
      const after = Number(new URL(url, "http://localhost").searchParams.get("after") ?? 0);
      return json(200, eventsAfter(after, upTo, 200));
    });
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const told: Array<[number, boolean]> = [];
    const stop = follow(902, (events, backlog) => told.push([events.length, backlog]), true);
    await vi.advanceTimersByTimeAsync(0);
    upTo = 5;
    await vi.advanceTimersByTimeAsync(FOLLOW_EVERY_MS);
    expect(told).toEqual([[3, true], [2, false]]);
    stop();
  });

  it("asks only for the kinds its listeners want, in one read", async () => {
    const asked = answering(() => json(200, { events: [], next: 0 }));
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const stops = [
      follow(903, () => undefined, false, ["round.ended"]),
      follow(903, () => undefined, false, ["rule.applied", "round.ended"]),
    ];
    await vi.advanceTimersByTimeAsync(FOLLOW_EVERY_MS + 10);
    const reads = asked.filter((one) => one.url.includes("/events/")).map((one) => new URL(one.url, "http://localhost").searchParams);
    expect(reads.map((query) => query.get("tail"))).toEqual(["true", null]);
    expect(reads[1]!.get("kinds")).toBe("round.ended,round.judged,rule.applied");
    stops.forEach((stop) => stop());
  });

  it("asks for every kind when one listener wants them all", async () => {
    const asked = answering(() => json(200, { events: [], next: 0 }));
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const stops = [follow(904, () => undefined, false, ["round.ended"]), follow(904, () => undefined)];
    await vi.advanceTimersByTimeAsync(FOLLOW_EVERY_MS + 10);
    expect(asked.filter((one) => one.url.includes("/events/")).map((one) => one.url)).toEqual(["/api/rounds/904/events/?tail=true", "/api/rounds/904/events/?after=0"]);
    stops.forEach((stop) => stop());
  });

  it("reads the backlog only of the kinds a replaying listener wants", async () => {
    const asked = answering(() => json(200, { events: [], next: 0 }));
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const stops = [follow(905, () => undefined, false, ["alert.seen"]), follow(905, () => undefined, true, ["rule.applied"])];
    await vi.advanceTimersByTimeAsync(0);
    expect(asked.filter((one) => one.url.includes("/events/")).map((one) => one.url)).toEqual(["/api/rounds/905/events/?kinds=round.ended%2Cround.judged%2Crule.applied"]);
    stops.forEach((stop) => stop());
  });
});

describe("follow across a page change", () => {
  it("keeps one events read in flight when every listener leaves and a new one comes while a read is out", async () => {
    let inFlight = 0;
    let most = 0;
    const releases: Array<() => void> = [];
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
      if (!String(input).includes("/events/")) return Promise.resolve(json(200, {}));
      inFlight += 1;
      most = Math.max(most, inFlight);
      return new Promise<Response>((done) => releases.push(() => {
        inFlight -= 1;
        done(json(200, { events: [], next: 0, more: false }));
      }));
    }));
    const leaving = follow(906, () => undefined, true);
    await vi.waitFor(() => expect(releases.length).toBe(1));
    leaving();
    const coming = follow(906, () => undefined, true);
    await new Promise((done) => setTimeout(done, 20));
    expect(most).toBe(1);
    releases.splice(0).forEach((release) => release());
    coming();
  });
});

describe("follow when every pane leaves and a new one comes after the read answered", () => {
  it("still reads the events no sooner than 2 s after the last read", async () => {
    const at: number[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      if (String(input).includes("/events/")) at.push(Date.now());
      return json(200, { events: [], next: 0, more: false });
    }));
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
    for (let pane = 0; pane < 4; pane += 1) {
      const leaving = follow(931, () => undefined, false, ["rule.applied"]);
      await vi.advanceTimersByTimeAsync(FOLLOW_AT_MOST_EVERY_MS / 4);
      leaving();
    }
    const staying = follow(931, () => undefined, false, ["rule.applied"]);
    await vi.advanceTimersByTimeAsync(FOLLOW_AT_MOST_EVERY_MS);
    staying();
    const gaps = at.slice(1).map((one, index) => one - at[index]!);
    expect(at.length).toBeGreaterThan(1);
    expect(Math.min(...gaps)).toBeGreaterThanOrEqual(FOLLOW_AT_MOST_EVERY_MS);
  });
});

describe("follow after the round ends", () => {
  it("stops reading once the events page says the round is judged, with or without the judged event in hand", async () => {
    const asked = answering(() => json(200, { events: [], next: 0, judged: true }));
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const stop = follow(909, () => undefined, true);
    await vi.advanceTimersByTimeAsync(0);
    const reads = asked.length;
    expect(reads).toBe(1);
    await vi.advanceTimersByTimeAsync(FOLLOW_AFTER_END_EVERY_MS * 3);
    expect(asked.length).toBe(reads);
    stop();
  });

  it("keeps reading, more slowly, until the round is judged, so the losses written after the end reach the panes", async () => {
    const written = [
      { id: 1, kind: "round.ended", at: "2026-01-01T00:00:00Z", player_side: "", body: { reason: "defender_failed" } },
      { id: 2, kind: "objective.lost", at: "2026-01-01T00:01:00Z", player_side: "", body: { key: "a", name: "A", penalty: true } },
      { id: 3, kind: "round.judged", at: "2026-01-01T00:05:00Z", player_side: "", body: {} },
    ];
    let upTo = 1;
    const asked = answering((url) => {
      const after = Number(new URL(url, "http://localhost").searchParams.get("after") ?? 0);
      const events = written.filter((one) => one.id > after && one.id <= upTo);
      return json(200, { events, next: events.length ? events[events.length - 1]!.id : after });
    });
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const kinds: string[] = [];
    const stop = follow(908, (events) => kinds.push(...events.map((one) => one.kind)), true);
    await vi.advanceTimersByTimeAsync(0);
    upTo = 2;
    await vi.advanceTimersByTimeAsync(FOLLOW_EVERY_MS);
    expect(kinds).toEqual(["round.ended"]);
    await vi.advanceTimersByTimeAsync(FOLLOW_AFTER_END_EVERY_MS);
    expect(kinds).toEqual(["round.ended", "objective.lost"]);
    upTo = 3;
    await vi.advanceTimersByTimeAsync(FOLLOW_AFTER_END_EVERY_MS);
    const readsWhenJudged = asked.length;
    await vi.advanceTimersByTimeAsync(FOLLOW_AFTER_END_EVERY_MS * 3);
    expect(kinds).toEqual(["round.ended", "objective.lost", "round.judged"]);
    expect(asked.length).toBe(readsWhenJudged);
    stop();
  });
});

describe("follow when the events read fails", () => {
  it("waits twice as long after each failed read in a row, up to the limit", async () => {
    const at: number[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      if (String(input).includes("/events/")) at.push(Date.now());
      return json(503, { errors: [{ path: "", code: "unavailable" }] });
    }));
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
    const stop = follow(933, () => undefined, false, ["rule.applied"]);
    await vi.advanceTimersByTimeAsync(0);
    for (const wait of [6_000, 12_000, 24_000, FOLLOW_BACKOFF_LIMIT_MS, FOLLOW_BACKOFF_LIMIT_MS]) await vi.advanceTimersByTimeAsync(wait);
    stop();
    const gaps = at.slice(1).map((one, index) => one - at[index]!);
    expect(gaps).toEqual([6_000, 12_000, 24_000, FOLLOW_BACKOFF_LIMIT_MS, FOLLOW_BACKOFF_LIMIT_MS]);
  });

  it("stops reading once the platform says the viewer is not signed in", async () => {
    const asked = answering(() => json(403, { errors: [{ path: "", code: "not_signed_in" }] }));
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
    const stop = follow(934, () => undefined, false, ["rule.applied"]);
    await vi.advanceTimersByTimeAsync(0);
    expect(asked.filter((one) => one.url.includes("/events/")).length).toBe(1);
    await vi.advanceTimersByTimeAsync(FOLLOW_BACKOFF_LIMIT_MS * 4);
    expect(asked.filter((one) => one.url.includes("/events/")).length).toBe(1);
    stop();
  });
});

describe("followNow", () => {
  it("reads the events before the period, so a change shown in one pane reaches the others, and never sooner than 2 s after the last read", async () => {
    let upTo = 2;
    answering((url) => {
      const after = Number(new URL(url, "http://localhost").searchParams.get("after") ?? 0);
      return json(200, eventsAfter(after, upTo, 200));
    });
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
    const told: Array<[number, boolean]> = [];
    const stop = follow(932, (events, backlog) => told.push([events.length, backlog]), true);
    await vi.advanceTimersByTimeAsync(0);
    upTo = 3;
    followNow(932);
    await vi.advanceTimersByTimeAsync(FOLLOW_AT_MOST_EVERY_MS - 1);
    expect(told).toEqual([[2, true]]);
    await vi.advanceTimersByTimeAsync(1);
    expect(told).toEqual([[2, true], [1, false]]);
    stop();
  });

  it("reads again right after a read that was already under way", async () => {
    const asked = answering(() => json(200, { events: [], next: 0 }));
    const fetched = globalThis.fetch;
    const waiting: Array<() => void> = [];
    vi.stubGlobal("fetch", (input: RequestInfo | URL, init?: RequestInit) => new Promise<Response>((done) => {
      waiting.push(() => void (fetched as typeof fetch)(input, init).then(done));
    }));
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
    const stop = follow(907, () => undefined, true);
    await vi.advanceTimersByTimeAsync(0);
    followNow(907);
    for (let turn = 0; turn < 2; turn += 1) {
      waiting.shift()?.();
      await vi.advanceTimersByTimeAsync(0);
    }
    await vi.advanceTimersByTimeAsync(FOLLOW_AT_MOST_EVERY_MS);
    waiting.shift()?.();
    await vi.advanceTimersByTimeAsync(0);
    expect(asked.filter((one) => one.url.includes("/events/")).length).toBe(2);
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
