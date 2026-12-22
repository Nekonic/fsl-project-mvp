import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, call, REQUEST_TIMEOUT_MS } from "./client";
import { follow, holdAllocation, REOPEN_AFTER_MS, REOPEN_AT_MOST_MS } from "./follow";
import { FakeEventSource } from "../testing/fakeEventSource";

interface Asked {
  url: string;
  method: string;
  csrf: string | null;
  body: unknown;
}

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function refusal(status: number, code: string): Response {
  return json(status, { errors: [{ path: "", code }] });
}

function answering(answer: (url: string) => Response): Asked[] {
  const asked: Asked[] = [];
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    asked.push({
      url: String(input),
      method: init?.method ?? "GET",
      csrf: new Headers(init?.headers).get("X-CSRFToken"),
      body: init?.body ? JSON.parse(String(init.body)) : undefined,
    });
    return answer(String(input));
  }));
  return asked;
}

beforeEach(() => {
  document.cookie = "cr_csrf=first";
});

describe("a write", () => {
  const LOOT = { value: "alice" };
  const submit = () => call("post", "/api/rounds/{round_id}/attack/loot/", { params: { round_id: 4 }, body: LOOT });

  it("carries the CSRF cookie, and after csrf_failed is sent once more with the renewed cookie and the same body", async () => {
    let refused = false;
    const asked = answering((url) => {
      if (url === "/api/auth/csrf/") {
        document.cookie = "cr_csrf=second";
        return json(200, {});
      }
      if (refused) return json(200, {});
      refused = true;
      return refusal(403, "csrf_failed");
    });
    await submit();
    const write = { url: "/api/rounds/4/attack/loot/", method: "POST", body: LOOT };
    expect(asked).toEqual([
      { ...write, csrf: "first" },
      { url: "/api/auth/csrf/", method: "GET", csrf: null, body: undefined },
      { ...write, csrf: "second" },
    ]);
  });

  it("gives up when the renewed cookie is refused too", async () => {
    let writes = 0;
    answering((url) => {
      if (url === "/api/auth/csrf/") return json(200, {});
      writes += 1;
      return writes < 4 ? refusal(403, "csrf_failed") : json(200, {});
    });
    const failed = await submit().catch((error: unknown) => error);
    expect((failed as ApiError).code).toBe("csrf_failed");
    expect(writes).toBe(2);
  });
});

it("ends a call the server never answers at the request timeout", async () => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
  vi.stubGlobal("fetch", vi.fn((_: RequestInfo | URL, init?: RequestInit) => new Promise<Response>((_resolve, reject) => {
    init?.signal?.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")));
  })));
  const waiting = call("get", "/api/rounds/{round_id}/score/", { params: { round_id: 1 } }).catch((error: unknown) => error);
  await vi.advanceTimersByTimeAsync(REQUEST_TIMEOUT_MS + 1);
  expect(((await waiting) as ApiError).code).toBe("timeout");
});

describe("a round's event stream", () => {
  it("is one for every pane that listens, from the newest event, and closes with the last of them", () => {
    const stops = [follow(901, () => undefined, ["round.ended"]), follow(901, () => undefined)];
    expect(FakeEventSource.of(901).map((one) => one.url)).toEqual(["/api/rounds/901/events/stream/?tail=true"]);
    stops[0]!();
    expect(FakeEventSource.of(901)[0]!.closed).toBe(false);
    stops[1]!();
    expect(FakeEventSource.of(901)[0]!.closed).toBe(true);
  });

  it("closes for good once the platform says the round is settled", () => {
    const stop = follow(904, () => undefined);
    const stream = FakeEventSource.live(904)!;
    stream.state(20, true);
    expect(stream.closed).toBe(true);
    stop();
    follow(904, () => undefined);
    expect(FakeEventSource.of(904)).toHaveLength(1);
  });

  it("opens again after the last event heard, waiting twice as long after each failure up to 30 s", async () => {
    answering(() => refusal(503, "unavailable"));
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    follow(933, () => undefined);
    FakeEventSource.live(933)!.state(7);
    FakeEventSource.live(933)!.send({ id: 8, kind: "rule.applied" });
    for (const seconds of [3, 6, 12, 24, 30, 30]) {
      FakeEventSource.live(933)!.fail();
      await vi.advanceTimersByTimeAsync(seconds * 1000 - 1);
      expect(FakeEventSource.live(933)).toBeUndefined();
      await vi.advanceTimersByTimeAsync(1);
      expect(FakeEventSource.live(933)!.url).toBe("/api/rounds/933/events/stream/?after=8");
    }
  });

  it("stays closed once the platform says the viewer may not read the round", async () => {
    answering(() => refusal(403, "not_a_player"));
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    follow(934, () => undefined);
    FakeEventSource.live(934)!.fail();
    await vi.advanceTimersByTimeAsync(REOPEN_AFTER_MS + REOPEN_AT_MOST_MS);
    expect(FakeEventSource.of(934)).toHaveLength(1);
  });
});

describe("an open page's hold on its range", () => {
  const MINUTE_MS = 60_000;

  it("sends one heartbeat a minute however many hold it, from the first hold to the last release", async () => {
    vi.useFakeTimers();
    const asked = answering(() => json(200, { expires_at: "2026-01-01T00:30:00Z" }));
    const releases = [holdAllocation(77), holdAllocation(5, 77)];
    expect(asked.map(({ url, method }) => `${method} ${url}`)).toEqual(["POST /api/allocations/77/heartbeat/"]);
    releases[0]!();
    releases[0]!();
    await vi.advanceTimersByTimeAsync(MINUTE_MS);
    expect(asked).toHaveLength(2);
    releases[1]!();
    await vi.advanceTimersByTimeAsync(MINUTE_MS * 3);
    expect(asked).toHaveLength(2);
  });

  it("keeps beating while the platform is out and stops once the range is closed", async () => {
    vi.useFakeTimers();
    let answer = () => refusal(503, "unavailable");
    const asked = answering(() => answer());
    holdAllocation(78);
    await vi.advanceTimersByTimeAsync(MINUTE_MS * 2);
    expect(asked).toHaveLength(3);
    answer = () => refusal(409, "allocation_closed");
    await vi.advanceTimersByTimeAsync(MINUTE_MS * 4);
    expect(asked).toHaveLength(4);
  });
});
