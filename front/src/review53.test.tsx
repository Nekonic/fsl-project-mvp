import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { forgetServerClock } from "./api/serverClock";
import { RoundHeader } from "./console/RoundHeader";
import { actionFacts } from "./pages/Debrief";
import { RuleTestSection, RuleTestTable } from "./panes/RuleBench";
import { forgetRounds, hearMistakesLeft } from "./roundMemory";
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

const tally = (count: number, alerted = 0) => ({ count, refused: 0, alerted, denied: 0, passed: count });

describe("IDS rule test: one name for the tool runs, a reason, a count on every rule (review r53 N5)", () => {
  const result = {
    test: 950, ok: true, passed: true, failed_benign: [], untested_benign: [], denied_customers: [], errors: [], untested: [], against_applied: [], cases: [],
    summary: { attack_cases: tally(0), tool_cases: tally(6, 6), probe_cases: tally(0), benign_cases: tally(1), attacker_requests: { count: 0, refused: 0, denied: 0, passed: 0 }, tool_runs: { count: 1, denied: 0, untested: 1 } },
    untested_tools: [{ tool: "sqlmap", runs: 1, denied: 0 }],
  };

  it("lists the runs its summary counts under the same name, with why they were not tested", () => {
    render(<RuleTestSection engine="ids" stale={false} result={result as never} />);
    const heads = [...document.querySelectorAll(".pane-section-head h2")].map((one) => one.textContent ?? "");
    expect(heads).toContain(t("r42.rule_test.section.tool_runs"));
    expect(heads).not.toContain(t("rule_test.untested"));
    expect(screen.getByText(t("r53.rule_test.untested_runs.ids"))).toBeTruthy();
    expect(screen.getByText(t("r26.rule_test.tool_runs", { tool: "sqlmap", runs: "1" }))).toBeTruthy();
  });

  it("ends every rule line with its match count, the debrief's unit, one match included", () => {
    const many = Array.from({ length: 2085 }, () => ({ rule: "9000001", signature: "SQLi attempt - URI" }));
    render(<RuleTestTable cases={[{ case: "sqlmap", malicious: true, alerted: true, refused: null, corroborated: null, recorded_run: true, kind: "tool" as const, sent: false, denied: false,
      alerts: [...many, { rule: "9000003", signature: "SQLi UNION" }, { rule: "9000004", signature: "SQLi sleep" }] }]} />);
    expect(screen.getByText(t("r53.rule_test.rule_matches", { count: "2,085" }).replace(/\u00a0/g, " "))).toBeTruthy();
    expect(screen.getAllByText(t("r53.rule_test.rule_matches", { count: "1" }).replace(/\u00a0/g, " "))).toHaveLength(2);
  });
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

describe("the round bar takes a counted mistake from the rule test's answer (review r53 N8)", () => {
  it("lowers the chances left as the answer lands, before any read of the defence state", async () => {
    const asked: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      asked.push(url);
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url === `/api/rounds/${ROUND}/`) return json({ ...SHOWN, phase: "running", ended: null, end_reason: "", ends_at: LATER, judge_at: null });
      if (url.includes("/state/")) return json(stateOf(3));
      return json([]);
    }));
    render(<RoundHeader round={ROUND} side="defence" />);
    await waitFor(() => expect(document.querySelector(".roundbar")?.textContent).toContain(t("mistakes.left", { left: 3, allowed: 3 })));
    const reads = asked.filter((url) => url.includes("/state/")).length;
    act(() => hearMistakesLeft(ROUND, 2));
    expect(document.querySelector(".roundbar")?.textContent).toContain(t("mistakes.left", { left: 2, allowed: 3 }));
    expect(asked.filter((url) => url.includes("/state/")).length).toBe(reads);
  });
});
