import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { forgetServerClock } from "./api/serverClock";
import { actionFacts } from "./pages/Debrief";
import { forgetRounds } from "./roundMemory";
import { t } from "./strings";

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  forgetRounds();
  forgetServerClock();
  try {
    localStorage.clear();
  } catch {
    return;
  }
  history.replaceState(null, "", "/");
});

describe("debrief action rows carry the same refusal cells (review r53 N6)", () => {
  it("shows deny beside the rules' refusals when both are 0", () => {
    const row = { lane: "attack", kind: "case", at: null, case: "c", tool: "sqlmap", origin: "5.188.10.10", alerted_requests: 3, blocked: 0, denied: 0, limited: 0, actions: [] };
    expect(actionFacts(row as never).slice(-2)).toEqual([[t("r32.debrief.fact.blocked"), "0건"], [t("r40.debrief.fact.denied"), "0건"]]);
  });
});

const ROUND = 4100;
const PLAYERS = [
  { side: "attack", client: "bot", username: "", bot_name: "b", step: "", bot_run: null, left_of_round_s: null },
  { side: "defence", client: "human", username: "blue", bot_name: "", step: "", bot_run: null, left_of_round_s: null },
];
const LATER = new Date(Date.now() + 3_600_000).toISOString();
const SHOWN = { round: ROUND, allocation: 960, wargame: "board", problem: null, matchup: "def_vs_bot", phase: "ended", ending: false, players: PLAYERS,
  started: "2026-01-01T00:00:00Z", ends_at: "2026-01-01T00:10:00Z", ended: "2026-01-01T00:10:00Z", end_reason: "time_limit", ended_by: "", ended_by_role: "", operated: true, judge_at: LATER };
const stateOf = (left: number) => ({ round: ROUND, matchup: "def_vs_bot", phase: "running", started: null, ends_at: null, end_reason: "",
  brief: { title: "Board", summary: "", body: "" }, target: { public_url: "http://board.com/", hosts: ["board.com"] },
  objectives: [{ key: "a", name: "Objective A", state: "kept", seen: null }], origins: [], remaining: { origin: "5.188.10.10", left: 3, total: 5, spent: [] }, takes_loot: true,
  ids: { version: 1 }, waf: { version: 1 }, alerts_total: 0, mistakes: { counted: true, allowed: 3, left, made: [] } });
const PENDING = { pending: true, objectives: { lost: [], kept: [{ key: "a", name: "Objective A" }] }, free_actions: { by_origin: [] }, mistakes: [] };
const ENDED_EVENT = { id: 7, kind: "round.ended", at: "2026-01-01T00:10:00Z", player_side: null, body: { reason: "time_limit" } };

describe("one read per resource when the result opens (review r53 N7)", () => {
  it("reads the round, the score, the side's state and the range once after 결과 보기, whatever end event the console heard", async () => {
    localStorage.setItem("cr_signed_in", "1");
    const asked: string[] = [];
    let eventReads = 0;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      asked.push(url.replace(/\?.*/, ""));
      if (url.includes("/api/me/")) return json({ user: "blue", is_staff: false, must_change_password: false });
      if (url.includes("/events/")) {
        eventReads += 1;
        return json(eventReads === 1 ? { events: [], next: 6 } : { events: eventReads === 2 ? [ENDED_EVENT] : [], next: 7, more: false });
      }
      if (url === `/api/rounds/${ROUND}/`) return json(SHOWN);
      if (url.includes("/state/")) return json({ ...stateOf(3), phase: "ended", end_reason: "time_limit" });
      if (url.includes("/score/")) return json(PENDING);
      if (url.includes("/allocations/960/")) return json({ allocation: 960, closed: false, rounds: [], objective_fallen: false });
      return json([]);
    }));
    history.replaceState(null, "", `/rounds/${ROUND}/defence`);
    render(<App />);
    const button = await screen.findByText(t("round.see_result"));
    const before = asked.length;
    fireEvent.click(button);
    await screen.findByText("Objective A");
    await waitFor(() => expect(eventReads).toBeGreaterThanOrEqual(2), { timeout: 8000 });
    await act(async () => {
      for (let turn = 0; turn < 30; turn += 1) await Promise.resolve();
    });
    const after = asked.slice(before).filter((url) => !url.includes("/events/"));
    const counted = (path: string) => after.filter((url) => url === path).length;
    expect([`/api/rounds/${ROUND}/`, `/api/rounds/${ROUND}/score/`, `/api/rounds/${ROUND}/defence/state/`, "/api/allocations/960/"].map(counted)).toEqual([1, 1, 1, 1]);
  }, 15000);
});

