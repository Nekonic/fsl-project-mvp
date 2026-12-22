import { act, render } from "@testing-library/preact";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { useResource, type Resource } from "./hooks";
import { FakeEventSource, sendToRound } from "../testing/fakeEventSource";

const ROUND = 71;
const BEFORE_THE_READ = "2026-01-01T00:00:00Z";

let answer: () => Response | Promise<Response>;
let fetched: ReturnType<typeof vi.fn>;
let shown: Record<string, Pick<Resource<{ phase: string }>, "data" | "error" | "reload">>;

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function Pane({ name }: { name: string }) {
  shown[name] = useResource("/api/rounds/{round_id}/", { params: { round_id: ROUND } }, { refreshOn: { round: ROUND, kinds: ["player.joined"] } });
  return null;
}

async function settled(): Promise<void> {
  for (let turn = 0; turn < 3; turn += 1) {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10);
    });
  }
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
  shown = {};
  answer = () => json(200, { phase: "created" });
  fetched = vi.fn(async () => answer());
  vi.stubGlobal("fetch", fetched);
});

describe("a resource that follows the round", () => {
  it("is read again for an event of its kind after the read, not for an older one or another kind", async () => {
    render(<Pane name="a" />);
    await settled();
    sendToRound(ROUND, { id: 1, kind: "player.joined", at: BEFORE_THE_READ }, { id: 2, kind: "alert.seen" });
    await settled();
    expect(fetched).toHaveBeenCalledTimes(1);
    sendToRound(ROUND, { id: 3, kind: "player.joined" });
    await settled();
    expect(fetched).toHaveBeenCalledTimes(2);
  });

  it("is read again when the event stream reconnects, not when it first opens", async () => {
    render(<Pane name="a" />);
    await settled();
    const stream = FakeEventSource.live(ROUND)!;
    stream.state(5);
    await settled();
    expect(fetched).toHaveBeenCalledTimes(1);
    stream.drop();
    stream.state(5);
    await settled();
    expect(fetched).toHaveBeenCalledTimes(2);
  });
});

describe("a resource several panes read", () => {
  it("is asked for once while the read is out, and again by a pane that opens after the answer", async () => {
    let arrive: () => void = () => undefined;
    answer = () => new Promise((done) => {
      arrive = () => done(json(200, { phase: "created" }));
    });
    render(<><Pane name="a" /><Pane name="b" /></>);
    await settled();
    render(<Pane name="late" />);
    await settled();
    expect(fetched).toHaveBeenCalledTimes(1);
    arrive();
    await settled();
    expect(Object.values(shown).map((one) => one.data?.phase)).toEqual(["created", "created", "created"]);
    render(<Pane name="next" />);
    await settled();
    expect(fetched).toHaveBeenCalledTimes(2);
  });

  it("shows every pane the answer to a reload one of them asked for right after the first answer", async () => {
    render(<><Pane name="a" /><Pane name="b" /></>);
    await act(async () => {
      for (let turn = 0; turn < 20; turn += 1) await Promise.resolve();
    });
    expect(shown.b!.data?.phase).toBe("created");
    answer = () => json(200, { phase: "running" });
    act(() => shown.a!.reload());
    await settled();
    expect([shown.a!.data?.phase, shown.b!.data?.phase]).toEqual(["running", "running"]);
  });
});

describe("a read that fails after an answer", () => {
  it.each([
    [403, "not_a_player", undefined],
    [429, "too_many", "created"],
    [503, "unavailable", "created"],
  ])("with %i %s leaves the phase %s on the screen, and a reload that answers clears the error", async (status, code, left) => {
    render(<Pane name="a" />);
    await settled();
    answer = () => json(status, { errors: [{ path: "", code }] });
    shown.a!.reload();
    await settled();
    expect([shown.a!.error?.code, shown.a!.data?.phase]).toEqual([code, left]);
    answer = () => json(200, { phase: "running" });
    shown.a!.reload();
    await settled();
    expect([shown.a!.error, shown.a!.data?.phase]).toEqual([undefined, "running"]);
  });
});
