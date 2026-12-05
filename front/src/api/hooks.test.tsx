import { cleanup, render } from "@testing-library/preact";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FOLLOW_EVERY_MS } from "./follow";
import { useResource } from "./hooks";

function json(body: unknown): Response {
  return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
}

function joined(id: number, at = "2026-01-01T00:00:00Z") {
  return { id, kind: "player.joined", at, player_side: "defence", body: {} };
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
  it("does not read again for events that were already there when the page opened, only for new ones", async () => {
    const reads: string[] = [];
    let fresh = false;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.startsWith("/api/rounds/71/events/")) {
        if (!url.includes("after=")) return json({ events: [joined(1), joined(2)], next: 2 });
        if (fresh && url.includes("after=2")) return json({ events: [joined(3, new Date().toISOString())], next: 3 });
        return json({ events: [], next: url.includes("after=3") ? 3 : 2 });
      }
      reads.push(url);
      return json({ round: 71 });
    }));
    render(<RoundRead round={71} />);
    await settle();
    await vi.advanceTimersByTimeAsync(10);
    await settle();
    expect(reads).toEqual(["/api/rounds/71/"]);
    fresh = true;
    await vi.advanceTimersByTimeAsync(FOLLOW_EVERY_MS + 10);
    await settle();
    await vi.advanceTimersByTimeAsync(10);
    await settle();
    expect(reads).toEqual(["/api/rounds/71/", "/api/rounds/71/"]);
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

  it("reads a resource once when a pane mounts while another pane's read of it is still out (review r49 B2)", async () => {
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
