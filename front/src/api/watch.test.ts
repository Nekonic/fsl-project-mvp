import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "./client";
import { REOPEN_AFTER_MS } from "./follow";
import { untilAllocation, watchAllocation, watchRange } from "./watch";
import { allocationStream, FakeEventSource, sayOn } from "../testing/fakeEventSource";

const MOVED = { ready: false, closed: false, settled: false };

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  FakeEventSource.opened.length = 0;
});

describe("watchAllocation", () => {
  it("hands on each state the allocation's stream sends and closes it once the platform says settled", () => {
    const heard: unknown[] = [];
    watchAllocation(71, (state) => heard.push(state));
    sayOn(allocationStream(71), MOVED);
    sayOn(allocationStream(71), { ready: false, closed: true, settled: true });

    expect(heard).toEqual([MOVED, { ready: false, closed: true, settled: true }]);
    expect(FakeEventSource.at(allocationStream(71)).every((one) => one.closed)).toBe(true);
  });

  it("opens the stream again after it failed, twice as long after each failure, and stops once the allocation is refused", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    let refuse = false;
    vi.stubGlobal("fetch", vi.fn(async () => (refuse ? json(403, { errors: [{ path: "", code: "not_operator" }] }) : json(200, {}))));
    watchAllocation(72, () => undefined);
    FakeEventSource.liveAt(allocationStream(72))!.fail();
    await vi.advanceTimersByTimeAsync(REOPEN_AFTER_MS - 1);
    expect(FakeEventSource.at(allocationStream(72))).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(1);
    expect(FakeEventSource.at(allocationStream(72))).toHaveLength(2);
    refuse = true;
    FakeEventSource.liveAt(allocationStream(72))!.fail();
    await vi.advanceTimersByTimeAsync(2 * REOPEN_AFTER_MS);
    await vi.advanceTimersByTimeAsync(60_000);
    expect(FakeEventSource.at(allocationStream(72))).toHaveLength(2);
  });

  it("stops hearing the stream once it is let go", () => {
    const heard: unknown[] = [];
    const stop = watchAllocation(73, (state) => heard.push(state));
    const source = FakeEventSource.liveAt(allocationStream(73))!;
    stop();
    source.said(MOVED);

    expect(source.closed).toBe(true);
    expect(heard).toEqual([]);
  });
});

describe("watchRange", () => {
  it("follows the staff range stream and hands on every state, since a range is never settled", () => {
    const heard = vi.fn();
    const stop = watchRange(heard);
    sayOn("/api/staff/range/stream/", { settled: false });
    sayOn("/api/staff/range/stream/", { settled: false });

    expect(heard).toHaveBeenCalledTimes(2);
    expect(FakeEventSource.liveAt("/api/staff/range/stream/")).toBeTruthy();
    stop();
  });
});

describe("untilAllocation", () => {
  it("reads once at once, then again only on each state, and answers the first read that is done", async () => {
    let reads = 0;
    let built = false;
    const waiting = untilAllocation(74, async () => {
      reads += 1;
      return built ? "ready" : "building";
    }, (said) => said === "ready", new AbortController().signal);
    await vi.waitFor(() => expect(reads).toBe(1));
    await new Promise((done) => setTimeout(done, 50));
    expect(reads).toBe(1);
    sayOn(allocationStream(74), MOVED);
    await vi.waitFor(() => expect(reads).toBe(2));
    built = true;
    sayOn(allocationStream(74), { ...MOVED, ready: true });

    expect(await waiting).toBe("ready");
    expect(reads).toBe(3);
    expect(FakeEventSource.at(allocationStream(74)).every((one) => one.closed)).toBe(true);
  });

  it("waits on through a read the network lost and gives up on a read the platform refused", async () => {
    let reads = 0;
    const waiting = untilAllocation(75, async () => {
      reads += 1;
      if (reads === 1) throw new ApiError(0, [{ path: "", code: "network" }]);
      throw new ApiError(409, [{ path: "range", code: "allocation_closed" }]);
    }, () => false, new AbortController().signal).catch((error: unknown) => error);
    await vi.waitFor(() => expect(reads).toBe(1));
    sayOn(allocationStream(75), MOVED);

    expect(((await waiting) as ApiError).code).toBe("allocation_closed");
    expect(FakeEventSource.at(allocationStream(75)).every((one) => one.closed)).toBe(true);
  });

  it("stops its stream and answers abort once the wait is abandoned", async () => {
    const abort = new AbortController();
    const waiting = untilAllocation(76, async () => "building", () => false, abort.signal).catch((error: unknown) => error);
    await vi.waitFor(() => expect(FakeEventSource.liveAt(allocationStream(76))).toBeTruthy());
    abort.abort();

    expect(((await waiting) as DOMException).name).toBe("AbortError");
    expect(FakeEventSource.at(allocationStream(76)).every((one) => one.closed)).toBe(true);
  });
});
