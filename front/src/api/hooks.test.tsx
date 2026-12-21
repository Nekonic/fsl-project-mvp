import { act, cleanup, render } from "@testing-library/preact";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useResource } from "./hooks";
import { FakeEventSource, sendToRound } from "../testing/fakeEventSource";

function json(body: unknown): Response {
  return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
}

function joined(id: number, at = "2026-01-01T00:00:00Z") {
  return { id, kind: "player.joined" as const, at, player_side: "defence" as const, body: {} };
}

function RoundRead({ round }: { round: number }) {
  useResource("/api/rounds/{round_id}/", { params: { round_id: round } }, { refreshOn: { round, kinds: ["player.joined"] } });
  return null;
}

async function settle(): Promise<void> {
  for (let turn = 0; turn < 20; turn += 1) await Promise.resolve();
}

beforeEach(() => {
  document.cookie = "cr_csrf=token";
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("useResource refreshOn", () => {
  it("reads again for an event that happened after its read, not for one from before it", async () => {
    const reads: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      reads.push(String(input));
      return json({ round: 71 });
    }));
    render(<RoundRead round={71} />);
    await settle();
    await vi.advanceTimersByTimeAsync(10);
    await settle();
    sendToRound(71, joined(1));
    await settle();
    await vi.advanceTimersByTimeAsync(10);
    await settle();
    expect(reads).toEqual(["/api/rounds/71/"]);
    sendToRound(71, joined(2, new Date().toISOString()));
    await settle();
    await vi.advanceTimersByTimeAsync(10);
    await settle();
    expect(reads).toEqual(["/api/rounds/71/", "/api/rounds/71/"]);
  });

  it("reads again when the event stream reconnects, since what it missed may have changed the state", async () => {
    const reads: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      reads.push(String(input));
      return json({ round: 73 });
    }));
    render(<RoundRead round={73} />);
    await settle();
    await vi.advanceTimersByTimeAsync(10);
    await settle();
    const stream = FakeEventSource.live(73)!;
    stream.state(5);
    await settle();
    expect(reads).toEqual(["/api/rounds/73/"]);
    stream.drop();
    stream.state(5);
    await settle();
    await vi.advanceTimersByTimeAsync(10);
    await settle();
    expect(reads).toEqual(["/api/rounds/73/", "/api/rounds/73/"]);
  });

  it("reads a resource once when several panes ask for it in the same pass", async () => {
    const reads: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      reads.push(String(input));
      return json({ matchup: "pvp" });
    }));
    function StateRead() {
      const state = useResource("/api/rounds/{round_id}/defence/state/", { params: { round_id: 72 } });
      return <span>{state.data ? "read" : "waiting"}</span>;
    }
    const shown = render(<><StateRead /><StateRead /><StateRead /></>);
    await settle();
    await vi.advanceTimersByTimeAsync(10);
    await settle();
    expect(reads).toEqual(["/api/rounds/72/defence/state/"]);
    expect(shown.getAllByText("read")).toHaveLength(3);
  });

  it("reads a resource once when a pane mounts while another pane's read of it is still out", async () => {
    const reads: string[] = [];
    const answers: Array<() => void> = [];
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
      reads.push(String(input));
      return new Promise<Response>((done) => answers.push(() => done(json([]))));
    }));
    function RulesRead() {
      const rules = useResource("/api/rounds/{round_id}/defence/ids/rules/versions/", { params: { round_id: 73 } });
      return <span>{rules.data ? "read" : "waiting"}</span>;
    }
    const first = render(<RulesRead />);
    await settle();
    await vi.advanceTimersByTimeAsync(500);
    const second = render(<RulesRead />);
    await settle();
    await vi.advanceTimersByTimeAsync(500);
    expect(reads).toEqual(["/api/rounds/73/defence/ids/rules/versions/"]);
    answers.splice(0).forEach((answer) => answer());
    await settle();
    await vi.advanceTimersByTimeAsync(10);
    await settle();
    expect(first.getAllByText("read").length + second.getAllByText("read").length).toBeGreaterThanOrEqual(2);
  });
});

describe("useResource reload", () => {
  it("reads again for a reload asked after the read answered, though the pass that read first has not ended", async () => {
    let phase = "starting";
    const reads = vi.fn(async () => json({ round: 75, phase }));
    vi.stubGlobal("fetch", reads);
    let reloadFirst = () => undefined as void;
    function First() {
      const read = useResource("/api/rounds/{round_id}/", { params: { round_id: 75 } });
      reloadFirst = read.reload;
      return <p data-testid="first">{read.data?.phase}</p>;
    }
    function Second() {
      const read = useResource("/api/rounds/{round_id}/", { params: { round_id: 75 } });
      return <p data-testid="second">{read.data?.phase}</p>;
    }
    const shown = render(<><First /><Second /></>);
    await settle();
    expect(shown.getByTestId("second").textContent).toBe("starting");
    phase = "running";
    act(() => reloadFirst());
    await settle();
    expect(reads).toHaveBeenCalledTimes(2);
    expect([shown.getByTestId("first").textContent, shown.getByTestId("second").textContent]).toEqual(["running", "running"]);
  });

  it("joins the pass's read still out for a reload asked before it answered, and sends no second request", async () => {
    const answers: Array<() => void> = [];
    const reads = vi.fn(() => new Promise<Response>((done) => answers.push(() => done(json({ round: 76, phase: "running" })))));
    vi.stubGlobal("fetch", reads);
    let reloadFirst = () => undefined as void;
    function First() {
      const read = useResource("/api/rounds/{round_id}/", { params: { round_id: 76 } });
      reloadFirst = read.reload;
      return <p data-testid="first">{read.data?.phase}</p>;
    }
    function Second() {
      const read = useResource("/api/rounds/{round_id}/", { params: { round_id: 76 } });
      return <p data-testid="second">{read.data?.phase}</p>;
    }
    const shown = render(<><First /><Second /></>);
    await settle();
    act(() => reloadFirst());
    await settle();
    expect(reads).toHaveBeenCalledTimes(1);
    answers.splice(0).forEach((answer) => answer());
    await settle();
    expect([shown.getByTestId("first").textContent, shown.getByTestId("second").textContent]).toEqual(["running", "running"]);
  });
});

interface Seen {
  data: unknown;
  error: string | undefined;
  reload: () => void;
}

function stateOf(round: number, seen: Seen[]) {
  function StateRead() {
    const state = useResource("/api/rounds/{round_id}/defence/state/", { params: { round_id: round } });
    seen.push({ data: state.data, error: state.error?.code, reload: state.reload });
    return null;
  }
  return <StateRead />;
}

function failing(status: number, code: string): Response {
  return new Response(JSON.stringify({ errors: [{ path: "", code }] }), { status, headers: { "Content-Type": "application/json" } });
}

async function passTurns(): Promise<void> {
  await settle();
  await vi.advanceTimersByTimeAsync(10);
  await settle();
}

describe("useResource after a failed read", () => {
  it("drops the failed read's error once a reload answers", async () => {
    const answers = [failing(503, "server_error"), json({ matchup: "pvp" })];
    vi.stubGlobal("fetch", vi.fn(async () => answers.shift()!));
    const seen: Seen[] = [];
    render(stateOf(81, seen));
    await passTurns();
    expect(seen.at(-1)!.error).toBe("server_error");
    seen.at(-1)!.reload();
    await passTurns();
    expect(seen.at(-1)!.data).toEqual({ matchup: "pvp" });
    expect(seen.at(-1)!.error).toBeUndefined();
  });

  it.each([
    [403, "not_a_player", false],
    [404, "unknown_round", false],
    [429, "too_many", true],
    [503, "unavailable", true],
  ])("after a %i (%s) the data read before is kept: %s", async (status, code, kept) => {
    const answers = [json({ matchup: "pvp" }), failing(status, code)];
    vi.stubGlobal("fetch", vi.fn(async () => answers.shift()!));
    const seen: Seen[] = [];
    render(stateOf(82 + status, seen));
    await passTurns();
    expect(seen.at(-1)!.data).toEqual({ matchup: "pvp" });
    seen.at(-1)!.reload();
    await passTurns();
    expect(seen.at(-1)!.error).toBe(code);
    expect(seen.at(-1)!.data).toEqual(kept ? { matchup: "pvp" } : undefined);
  });
});
