import { cleanup, render, screen, waitFor } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { RoundHeader } from "../console/RoundHeader";
import { freeActionLines, lossOrBlock } from "../pages/Debrief";
import { t } from "../strings";
import { matchupTileLook, pvpTileLook } from "../ui";
import { Objectives } from "./Objectives";
import { deniedRuns, UntestedTools } from "./RuleBench";

function answer(route: (url: string) => unknown) {
  return vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    const body = url.includes("/events/") ? { events: [], next: 0 } : route(url);
    return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
  });
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("ended console objective cards", () => {
  it("shows detection and response once judged, both O and X", async () => {
    vi.stubGlobal("fetch", answer((url) => (url.includes("/score/")
      ? { pending: false, objectives: { lost: [{ key: "a", name: "Objective A", difficulty: 1, detected: true, responded: false, response_seconds: null, attributed_marker: null, penalty: false }], kept: [], weighted: 1 }, free_actions: { by_origin: [] } }
      : { phase: "ended", objectives: [{ key: "a", name: "Objective A", state: "lost", seen: true }] })));
    render(<Objectives round={51} side="defence" placement="main" />);
    await waitFor(() => expect(screen.getByText(t("r24.objective.responded", { mark: t("mark.no") }))).toBeTruthy());
    expect(screen.getByText(t("r24.objective.detected", { mark: t("mark.yes") }))).toBeTruthy();
  });

  it("shows no live detection mark after the end while the judge is pending", async () => {
    vi.stubGlobal("fetch", answer((url) => (url.includes("/score/")
      ? { pending: true, objectives: { lost: [], kept: [], weighted: 0 }, free_actions: { by_origin: [] } }
      : { phase: "ended", objectives: [{ key: "a", name: "Objective A", state: "lost", seen: true }] })));
    render(<Objectives round={52} side="defence" placement="main" />);
    await waitFor(() => expect(screen.getByText("Objective A")).toBeTruthy());
    expect(screen.queryByText(t("objective.seen"))).toBeNull();
  });
});

describe("round header after the time runs out", () => {
  it("offers the result as soon as the time is up, before the round reads as ended", async () => {
    const past = new Date(Date.now() - 2_000).toISOString();
    vi.stubGlobal("fetch", answer(() => ({ round: 53, allocation: 1, wargame: "board", problem: null, matchup: "pvp", phase: "running", ending: false, players: [], started: null, ends_at: past, ended: null, end_reason: null, operated: false })));
    render(<RoundHeader round={53} side="defence" />);
    await waitFor(() => expect(screen.getByText(t("round.see_result"))).toBeTruthy());
    expect(screen.queryByText(t("round.forfeit"))).toBeNull();
  });
});

describe("icons by matchup", () => {
  it("uses the flag for 1:1, the shield for defence against a bot and the swords for attack against a bot", () => {
    expect(matchupTileLook("pvp")).toBe(pvpTileLook);
    expect(matchupTileLook("def_vs_bot").icon).toBe("shield");
    expect(matchupTileLook("atk_vs_bot").icon).toBe("swords");
  });
});

describe("debrief rows", () => {
  it("keeps red for losses and blocks only", () => {
    expect(lossOrBlock({ lane: "both", kind: "origin.switched" })).toBe(false);
    expect(lossOrBlock({ lane: "both", kind: "objective.lost" })).toBe(true);
  });

  it("shows the query and status of each request and counts the requests not listed", () => {
    const row = { lane: "attack", kind: "free_actions", at: null, count: 1635, actions: [{ method: "GET", path: "/search/", query: "q=1'", status: 500 }, { method: "GET", path: "/" }] };
    expect(freeActionLines(row).map((line) => line.text)).toEqual(["GET /search/?q=1' 500", "GET /", t("r33.debrief.more_actions", { count: "1,633" })]);
  });

  it("names a shared command once and each request under it", () => {
    const row = { lane: "attack", kind: "free_actions", at: null, count: 2, actions: [
      { command: "curl -s 'http://board.com/search/?q=1'", method: "GET", path: "/search/?q=1", status: 200 },
      { command: "curl -s 'http://board.com/search/?q=1'", method: "GET", path: "/search/?q=1%27", status: 500 },
    ] };
    expect(freeActionLines(row).map((line) => [line.text, Boolean(line.nested)])).toEqual([
      ["curl -s 'http://board.com/search/?q=1'", false], ["GET /search/?q=1 200", true], ["GET /search/?q=1%27 500", true],
    ]);
  });

  it("folds a command's own requests under it", () => {
    const row = { lane: "attack", kind: "free_actions", at: null, count: 1, actions: [{ command: "curl -s http://board.com/search/?q=1", requests: [{ method: "GET", path: "/search/?q=1", status: 200 }] }] };
    expect(freeActionLines(row).map((line) => [line.text, Boolean(line.nested)])).toEqual([["curl -s http://board.com/search/?q=1", false], ["GET /search/?q=1 200", true]]);
  });
});

describe("tool runs in a rule test", () => {
  it("lists runs a tested deny covers under deny, and only the rest as untested", () => {
    expect(deniedRuns({ tool: "sqlmap", runs: 2, denied: 5 })).toBe(2);
    render(<UntestedTools tools={[{ tool: "sqlmap", runs: 1, denied: 1 }, { tool: "nikto", runs: 1, denied: 0 }]} />);
    expect(screen.getByText(t("r33.rule_test.denied_tools"))).toBeTruthy();
    expect(screen.getByText(t("r26.rule_test.tool_runs", { tool: "sqlmap", runs: "1" }))).toBeTruthy();
    expect(screen.getByText(t("r26.rule_test.tool_runs", { tool: "nikto", runs: "1" }))).toBeTruthy();
  });
});
