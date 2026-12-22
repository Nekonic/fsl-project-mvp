import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { forgetServerClock, noteServerDate, serverNow } from "../api/serverClock";
import { Result } from "./Result";
import { JudgeWait, ScoreReport } from "../panes/Score";
import { forgetRounds, rememberAllocation, rememberEndReason, rememberRound, rememberScore } from "../roundMemory";
import { t } from "../strings";
import { App } from "../App";
import { addressList, mistakeLines } from "../panes/Mistakes";
import { score } from "../../mock/fixtures/result";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
  forgetRounds();
  forgetServerClock();
  try {
    localStorage.clear();
  } catch {
    return;
  }
  history.replaceState(null, "", "/");
});

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

const notFound = () => json({ errors: [{ path: "", code: "not_found" }] }, 404);

const never = () => new Promise<Response>(() => undefined);

const roundDetail = (round: number, more: Record<string, unknown> = {}) => ({
  round, allocation: 900 + round, wargame: "w1", problem: null, matchup: "pvp", phase: "running", ending: false, players: [],
  started: "2026-01-01T00:00:00Z", ends_at: null, ended: null, end_reason: "", ended_by: "", ended_by_role: "", operated: true, judge_at: null, ...more,
});

const sideState = (round: number, more: Record<string, unknown> = {}) => ({
  round, matchup: "pvp", phase: "running", started: null, ends_at: null, end_reason: "",
  brief: { title: "First wargame", summary: "", body: "" }, target: { public_url: "https://w1.range.fsl.aps.or.kr/", hosts: ["w1.range.fsl.aps.or.kr"] },
  objectives: [{ key: "a", name: "Objective A", state: "lost", seen: true }, { key: "b", name: "Objective B", state: "kept", seen: null }],
  origins: [], remaining: { origin: null, left: 0, total: 0, spent: [] }, takes_loot: false, ...more,
});

const HUMAN_PLAYERS = [
  { side: "attack", client: "human", username: "red-player", bot_name: "", step: "", bot_run: null, left_of_round_s: null },
  { side: "defence", client: "human", username: "blue-player", bot_name: "", step: "", bot_run: null, left_of_round_s: null },
];

type ConsoleState = "waiting" | "running" | "ending" | "ended";

type Seat = "opener" | "joiner";

const LATER = new Date(Date.now() + 3_600_000).toISOString();

function roundOf(round: number, state: ConsoleState, seat: Seat) {
  const phase = state === "waiting" ? "starting" : state === "ended" ? "ended" : "running";
  return {
    round, allocation: 960, wargame: "w1", problem: null, matchup: "pvp", phase, ending: state === "ending", players: HUMAN_PLAYERS,
    started: state === "waiting" ? null : "2026-01-01T00:00:00Z", ends_at: state === "waiting" ? null : LATER,
    ended: state === "ended" ? "2026-01-01T00:10:00Z" : null, end_reason: state === "ended" ? "time_limit" : "",
    ended_by: "", ended_by_role: "", operated: seat === "opener", judge_at: state === "ended" ? LATER : null,
  };
}

function sideStateOf(round: number, state: ConsoleState) {
  const phase = state === "waiting" ? "starting" : state === "ended" ? "ended" : "running";
  return {
    round, matchup: "pvp", phase, started: null, ends_at: null, end_reason: "",
    brief: { title: "First wargame", summary: "", body: "" }, target: { public_url: "https://w1.range.fsl.aps.or.kr/", hosts: ["w1.range.fsl.aps.or.kr"] },
    objectives: [{ key: "a", name: "Objective A", state: "kept", seen: null }],
    origins: [], remaining: { origin: "5.188.10.10", left: 3, total: 5, spent: [] }, takes_loot: true,
    ids: { version: 1 }, waf: { version: 1 }, alerts_total: 0,
    mistakes: { counted: true, allowed: 3, left: 3, made: [] },
  };
}

const pendingKeptScore = { pending: true, objectives: { lost: [], kept: [{ key: "a", name: "Objective A" }] }, free_actions: { by_origin: [] }, mistakes: [] };

function answerFor(round: number, state: ConsoleState, seat: Seat) {
  return (url: string): Response => {
    if (url.includes("/events/")) return json({ events: [], next: 0 });
    if (url === `/api/rounds/${round}/`) return json(roundOf(round, state, seat));
    if (url.includes("/state/")) return json(sideStateOf(round, state));
    if (url.includes("/score/")) return state === "ended" ? json(pendingKeptScore) : json({ errors: [{ path: "", code: "round_running" }] }, 409);
    if (url.includes("/versions/")) return json([{ version: 1, applied_at: "2026-01-01T00:00:00Z", sha: "a", source: "setup" }]);
    return notFound();
  };
}

const ROUND = 4100;

const BOT_PLAYERS = [
  { side: "attack", client: "bot", username: "", bot_name: "b", step: "", bot_run: null, left_of_round_s: null },
  { side: "defence", client: "human", username: "blue", bot_name: "", step: "", bot_run: null, left_of_round_s: null },
];

const SHOWN = { round: ROUND, allocation: 960, wargame: "w1", problem: null, matchup: "def_vs_bot", phase: "ended", ending: false, players: BOT_PLAYERS,
  started: "2026-01-01T00:00:00Z", ends_at: "2026-01-01T00:10:00Z", ended: "2026-01-01T00:10:00Z", end_reason: "time_limit", ended_by: "", ended_by_role: "", operated: true, judge_at: LATER };

const stateOf = (left: number) => ({ round: ROUND, matchup: "def_vs_bot", phase: "running", started: null, ends_at: null, end_reason: "",
  brief: { title: "First wargame", summary: "", body: "" }, target: { public_url: "https://w1.range.fsl.aps.or.kr/", hosts: ["w1.range.fsl.aps.or.kr"] },
  objectives: [{ key: "a", name: "Objective A", state: "kept", seen: null }], origins: [], remaining: { origin: "5.188.10.10", left: 3, total: 5, spent: [] }, takes_loot: true,
  ids: { version: 1 }, waf: { version: 1 }, alerts_total: 0, mistakes: { counted: true, allowed: 3, left, made: [] } });

const PENDING = { pending: true, objectives: { lost: [], kept: [{ key: "a", name: "Objective A" }] }, free_actions: { by_origin: [] }, mistakes: [] };

const ENDED_EVENT = { id: 7, kind: "round.ended", at: "2026-01-01T00:10:00Z", player_side: null, body: { reason: "time_limit" } };

const MISTAKES_ALLOWED = 3;

const made = (at: string, address: string) => ({ kinds: ["customer_refused" as const], engine: "waf" as const, at, addresses: [address], requests: [] });

const three = [made("2026-12-02T18:50:00Z", "73.0.0.11"), made("2026-12-02T18:51:00Z", "73.0.0.12"), made("2026-12-02T18:52:00Z", "175.192.0.11")];
describe("the result of a round whose opponent Agent stopped", () => {
  it("says so in the header and the body and shows no taken or detected marks", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url.endsWith("/score/")) return json(score);
      if (url.endsWith(`/api/rounds/${ROUND}/`)) return json({ ...SHOWN, end_reason: "bot_failed", allocation: null, operated: false });
      return notFound();
    }));
    render(<Result params={{ round: String(ROUND) }} />);
    expect(await screen.findByText(t("result.bot_failed"))).toBeTruthy();
    expect(document.querySelector(".hero")?.textContent).toContain(t("end_reason.bot_failed"));
    expect(screen.queryByText("Accounts, partial")).toBeNull();
    expect(document.querySelectorAll(".page-body table")).toHaveLength(0);
  });
});

describe("result right after a forfeit", () => {
  it("shows the end reason, the wait, the tables and both buttons at the first paint, before any read answers", () => {
    rememberRound(roundDetail(107) as never);
    rememberAllocation({ allocation: 1007, wargame: "w1", slot: 1, ready: true, objective_fallen: false, opened: "2026-01-01T00:00:00Z", closed_reason: "", expires_at: "2026-01-01T00:30:00Z", closed: null, ended_rounds: 0, rounds: [] });
    rememberEndReason(107, "forfeit_attack");
    rememberScore(107, {
      pending: true,
      objectives: { lost: [], kept: [{ key: "board-auth-user-admin", name: "Admin account" }] },
      free_actions: { by_origin: [{ ip: "5.188.10.10", actions: 3, alerts: 1, refused: 0, cases: 0, case_alerts: 0, case_refused: 0, spent_at: null, spent_by: null }] },
    } as never);
    vi.stubGlobal("fetch", vi.fn(never));
    render(<Result params={{ round: "107" }} />);
    expect(document.querySelector(".hero")?.textContent).toContain(t("end_reason.forfeit_attack"));
    expect(screen.getByText(t("result.next_round"))).toBeTruthy();
    expect(screen.getByText(t("score.pending"))).toBeTruthy();
    expect(document.querySelectorAll(".page-body table")).toHaveLength(2);
  });

  it("paints nothing of the result until its reads answer, then all of it at once", async () => {
    let answerScore: (response: Response) => void = () => undefined;
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/score/")) return new Promise<Response>((done) => { answerScore = done; });
      if (url.endsWith("/api/rounds/109/")) return Promise.resolve(json(roundDetail(109, { phase: "ended", end_reason: "time_limit", allocation: null, operated: false })));
      if (url.includes("/state/")) return Promise.resolve(json(sideState(109)));
      return never();
    }));
    render(<Result params={{ round: "109" }} />);
    await new Promise((done) => setTimeout(done, 30));
    expect(document.querySelector(".hero")).toBeNull();
    expect(document.querySelector(".page-body table")).toBeNull();
    answerScore(json({
      pending: true, judge_at: null,
      objectives: { lost: [], kept: [{ key: "board-auth-user-admin", name: "Admin account" }] },
      free_actions: { by_origin: [] },
    }));
    await waitFor(() => expect(document.querySelector(".hero")).not.toBeNull());
    expect(document.querySelectorAll(".page-body table")).toHaveLength(1);
    expect(document.querySelector(".score-origins")).toBeNull();
  });

  it("counts down from the server's clock, not the browser's", () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(Date.parse("2026-01-01T00:00:00Z"));
    noteServerDate(new Date(Date.parse("2026-01-01T00:00:10Z")).toUTCString(), Date.now() - 20, Date.now());
    expect(Math.abs(serverNow() - Date.parse("2026-01-01T00:00:10.500Z"))).toBeLessThan(600);
    render(<JudgeWait judgeAt="2026-01-01T00:00:40Z" />);
    expect(screen.getByText(t("score.judge_in", { seconds: 30 }))).toBeTruthy();
  });

  it("shows the right count the moment the judge time arrives, not a count from when the wait first showed", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(Date.parse("2026-01-01T00:00:00Z"));
    const shown = render(<JudgeWait judgeAt={null} />);
    vi.setSystemTime(Date.parse("2026-01-01T00:00:05Z"));
    await act(() => shown.rerender(<JudgeWait judgeAt="2026-01-01T00:00:31Z" />));
    expect(screen.getByText(t("score.judge_in", { seconds: 26 }))).toBeTruthy();
  });
});

describe("the objective table right after a forfeit", () => {
  it("shows the objective table, marks hidden, from the first read while the round is still ending", async () => {
    const round = 3704;
    rememberEndReason(round, "forfeit_attack");
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => answerFor(round, "ending", "opener")(String(input))));
    history.replaceState(null, "", `/rounds/${round}/result?side=defence`);
    render(<Result params={{ round: String(round) }} />);
    await screen.findByText("Objective A");
    expect(screen.getByText(t("score.pending"))).toBeTruthy();
    const cells = [...document.querySelectorAll("td")].map((cell) => cell.textContent);
    expect(cells).not.toContain(t("mark.no"));
    expect(cells).not.toContain(t("mark.yes"));
  });

  it("keeps the table while the score read is refused just after the end", async () => {
    const round = 3705;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/score/")) return json({ errors: [{ path: "", code: "round_running" }] }, 409);
      return answerFor(round, "ended", "opener")(url);
    }));
    history.replaceState(null, "", `/rounds/${round}/result?side=attack`);
    render(<Result params={{ round: String(round) }} />);
    await screen.findByText("Objective A");
    expect(screen.queryByText(t("error.round_running"))).toBeNull();
  });
});

describe("one read per resource when the result opens", () => {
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

describe("a deny of many customers names a few and the count of the rest", () => {
  const eighty = Array.from({ length: 80 }, (_, at) => `10.20.${Math.floor(at / 250)}.${(at % 250) + 1}`);

  it("folds the addresses in the mistakes table", () => {
    const folded = t("addresses.folded", { shown: eighty.slice(0, 3).join(", "), rest: "77" });
    expect(addressList(eighty)).toBe(folded);
    const [made] = mistakeLines([{ kinds: ["customer_denied"], engine: "waf", at: "2026-12-05T00:00:00Z", addresses: eighty, requests: [] }]);
    expect(made!.line).toContain(folded);
    expect(made!.line).not.toContain(eighty[3]!);
  });

  it("lists three or fewer addresses as they are", () => {
    expect(addressList(["10.0.0.1", "10.0.0.2"])).toBe("10.0.0.1, 10.0.0.2");
  });
});

describe("the result of a round the defender lost by mistakes", () => {
  it("lists the three mistakes that ended it", () => {
    render(<ScoreReport score={{ ...score, mistakes: three, mistakes_allowed: MISTAKES_ALLOWED }} />);
    expect(screen.getByText(t("result.mistakes_title"))).toBeTruthy();
    expect(screen.getByText(t("result.mistakes_ended", { allowed: MISTAKES_ALLOWED }))).toBeTruthy();
    const said = document.body.textContent ?? "";
    for (const address of ["73.0.0.11", "73.0.0.12", "175.192.0.11"]) expect(said).toContain(address);
  });

  it("lists each mistake without a note on why it was counted, and restates no penalty rule, with no note on what its dash means", () => {
    const same = (at: string, address: string) => ({ kinds: ["customer_refused" as const], engine: "waf" as const, at, addresses: [address], requests: [] });
    const lost = score.objectives.lost.map((objective) => ({ ...objective, penalty: true, detected: false }));
    render(<ScoreReport score={{ ...score, pending: false, objectives: { ...score.objectives, lost }, mistakes: [same("2026-12-02T18:50:00Z", "73.0.0.11"), same("2026-12-02T18:51:00Z", "73.0.0.12"), same("2026-12-02T18:52:00Z", "175.192.0.11")], mistakes_allowed: MISTAKES_ALLOWED }} />);
    const said = document.body.textContent ?? "";
    expect(said).not.toContain("따로 셌습니다");
    expect(said).not.toContain("모두 잃은 것으로 셉니다");
    expect(said).not.toContain("—로 표시");
  });

  it("shows no mistake section when there were none", () => {
    render(<ScoreReport score={score} />);
    expect(screen.queryByText(t("result.mistakes_title"))).toBeNull();
  });
});
