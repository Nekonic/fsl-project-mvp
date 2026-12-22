import { describe, expect, it, vi } from "vitest";
import { ApiError } from "./client";
import { untilAllocation, watchAllocation } from "./watch";
import { allocationStream, FakeEventSource, sayOn } from "../testing/fakeEventSource";

const STREAM = allocationStream(71);
const BUILDING = { ready: false, closed: false, settled: false };

describe("a range's state stream", () => {
  it("hands on each state and closes for good with the settled one", () => {
    const heard: unknown[] = [];
    watchAllocation(71, (state) => heard.push(state));
    const settled = { ready: false, closed: true, settled: true };
    sayOn(STREAM, BUILDING);
    sayOn(STREAM, settled);
    expect(heard).toEqual([BUILDING, settled]);
    expect(FakeEventSource.liveAt(STREAM)).toBeUndefined();
  });

  it("opens again after a failure, twice as long after the next, and stays closed once the platform refuses the viewer", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    let status = 503;
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ errors: [{ path: "", code: "not_operator" }] }), { status })));
    watchAllocation(71, () => undefined);
    for (const seconds of [3, 6]) {
      FakeEventSource.liveAt(STREAM)!.fail();
      await vi.advanceTimersByTimeAsync(seconds * 1000 - 1);
      expect(FakeEventSource.liveAt(STREAM)).toBeUndefined();
      await vi.advanceTimersByTimeAsync(1);
      expect(FakeEventSource.liveAt(STREAM)).toBeTruthy();
    }
    status = 403;
    FakeEventSource.liveAt(STREAM)!.fail();
    await vi.advanceTimersByTimeAsync(120_000);
    expect(FakeEventSource.liveAt(STREAM)).toBeUndefined();
  });
});

describe("waiting for a range", () => {
  it("reads once at the start and once for each state, through a read the network lost, until the range is ready", async () => {
    const answers: Array<string | ApiError> = ["building", new ApiError(0, [{ path: "", code: "network" }]), "ready"];
    const read = vi.fn(async () => {
      const said = answers.shift()!;
      if (said instanceof ApiError) throw said;
      return said;
    });
    const waiting = untilAllocation(71, read, (said) => said === "ready", new AbortController().signal);
    for (const reads of [2, 3]) {
      await new Promise((done) => setTimeout(done, 10));
      expect(read).toHaveBeenCalledTimes(reads - 1);
      sayOn(STREAM, BUILDING);
    }
    expect(await waiting).toBe("ready");
    expect(FakeEventSource.liveAt(STREAM)).toBeUndefined();
  });

  it("ends with the refusal when the platform refuses the read", async () => {
    const refused = new ApiError(409, [{ path: "range", code: "allocation_closed" }]);
    await expect(untilAllocation(71, () => Promise.reject(refused), () => false, new AbortController().signal)).rejects.toBe(refused);
  });
});
