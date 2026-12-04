import { readFileSync } from "node:fs";
import { join } from "node:path";
import { act, cleanup, render, screen, waitFor } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { forgetServerClock, noteServerDate, serverNow } from "./api/serverClock";
import { Debrief, DebriefReport, rowParts } from "./pages/Debrief";
import { Result } from "./pages/Result";
import { RoundAttack } from "./pages/RoundAttack";
import { RoundDefence } from "./pages/RoundDefence";
import { RoundLobby } from "./pages/RoundLobby";
import { Kibana } from "./panes/Kibana";
import { Objectives } from "./panes/Objectives";
import { JudgeWait } from "./panes/Score";
import { readableAddress } from "./panes/Site";
import { inFileOrder } from "./panes/Waf";
import { latestPerTitle } from "./panes/staff/ProblemList";
import { forgetRounds, rememberAllocation, rememberEndReason, rememberMatchup, rememberRound, rememberScore } from "./roundMemory";
import { t } from "./strings";

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

const notFound = () => json({ errors: [{ path: "", code: "not_found" }] }, 404);
const running = () => json({ errors: [{ path: "", code: "round_running" }] }, 409);
const never = () => new Promise<Response>(() => undefined);

async function settle(): Promise<void> {
  for (let turn = 0; turn < 20; turn += 1) await Promise.resolve();
}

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

const roundDetail = (round: number, more: Record<string, unknown> = {}) => ({
  round, allocation: 900 + round, wargame: "board", problem: null, matchup: "pvp", phase: "running", ending: false, players: [],
  started: "2026-01-01T00:00:00Z", ends_at: null, ended: null, end_reason: "", ended_by: "", ended_by_role: "", operated: true, judge_at: null, ...more,
});

const sideState = (round: number, more: Record<string, unknown> = {}) => ({
  round, matchup: "pvp", phase: "running", started: null, ends_at: null, end_reason: "",
  brief: { title: "Board", summary: "", body: "" }, target: { public_url: "http://board.com/", hosts: ["board.com"] },
  objectives: [{ key: "a", name: "Objective A", state: "lost", seen: true }, { key: "b", name: "Objective B", state: "kept", seen: null }],
  origins: [], remaining: { origin: null, left: 0, total: 0, spent: [] }, takes_loot: false, ...more,
});

const judgedScore = { pending: false, objectives: { lost: [{ key: "a", name: "Objective A", detected: true, responded: true, penalty: false, response_seconds: 343, difficulty: 1 }], kept: [{ key: "b", name: "Objective B" }], weighted: 0 }, free_actions: { by_origin: [] }, mistakes: [] };
const pendingScore = { ...judgedScore, pending: true };

const MARK_WORDS = () => [t("objective.lost"), t("objective.kept"), t("objective.lost.defence"), t("objective.kept.defence"), "343"];

function shownMarks(): string[] {
  const text = document.body.textContent ?? "";
  return MARK_WORDS().filter((word) => text.includes(word));
}

const JUDGED_WORDS = () => [
  ...["mark.yes", "mark.no"].flatMap((mark) => [t("r24.objective.detected", { mark: t(mark as "mark.yes") }), t("r24.objective.responded", { mark: t(mark as "mark.yes") })]),
  "343",
];

function shownJudgedMarks(): string[] {
  const text = [...document.querySelectorAll(".objective-marks")].map((marks) => marks.textContent ?? "").join(" ");
  return JUDGED_WORDS().filter((word) => text.includes(word));
}

type Answer = (url: string) => Response | Promise<Response> | undefined;

function serve(answer: Answer) {
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url.includes("/events/")) return json({ events: [], next: 0 });
    return (await answer(url)) ?? notFound();
  }));
}

describe("achieved marks kept and no detection or response mark while the result is not judged (r36 B1, replaces r34 B1)", () => {
  const cases: Array<[string, (round: number) => Answer]> = [
    ["ending after a forfeit, the side's read still running", (round) => (url) => {
      if (url === `/api/rounds/${round}/`) return json(roundDetail(round, { ending: true }));
      if (url.includes("/state/")) return json(sideState(round));
      if (url.includes("/score/")) return running();
      return undefined;
    }],
    ["ended and pending", (round) => (url) => {
      if (url === `/api/rounds/${round}/`) return json(roundDetail(round, { phase: "ended", ended: "2026-01-01T00:10:00Z", end_reason: "forfeit_attack" }));
      if (url.includes("/state/")) return json(sideState(round, { phase: "ended" }));
      if (url.includes("/score/")) return json(pendingScore);
      return undefined;
    }],
    ["ended with the score read refused", (round) => (url) => {
      if (url === `/api/rounds/${round}/`) return json(roundDetail(round, { phase: "ended", ended: "2026-01-01T00:10:00Z", end_reason: "time_limit" }));
      if (url.includes("/state/")) return json(sideState(round, { phase: "ended" }));
      if (url.includes("/score/")) return running();
      return undefined;
    }],
    ["past its end time, not yet read as ended", (round) => (url) => {
      if (url === `/api/rounds/${round}/`) return json(roundDetail(round, { ends_at: "2020-01-01T00:00:00Z" }));
      if (url.includes("/state/")) return json(sideState(round));
      if (url.includes("/score/")) return running();
      return undefined;
    }],
  ];

  it.each(cases.flatMap(([name, answer]) => (["attack", "defence"] as const).flatMap((side) => (["aside", "aside-lead", "main"] as const).map((placement) => [name, side, placement, answer] as const))))(
    "%s: %s %s card keeps the achieved mark only", async (_name, side, placement, answer) => {
      serve(answer(101));
      render(<Objectives round={101} side={side} placement={placement} />);
      await screen.findByText("Objective A");
      await settle();
      expect(shownJudgedMarks()).toEqual([]);
      expect(shownMarks()).toEqual(expect.arrayContaining([t("objective.lost")]));
      expect(document.querySelectorAll(".objective-line.is-lost")).toHaveLength(1);
    });

  it.each([["attack", RoundAttack], ["defence", RoundDefence]] as const)("shows no detection or response mark anywhere on the whole %s console while it is pending", async (side, Page) => {
    serve(cases[1]![1](102));
    render(<Page params={{ round: "102" }} />);
    await screen.findAllByText("Objective A");
    await settle();
    expect(shownJudgedMarks()).toEqual([]);
    expect(document.body.textContent).toContain(t("end_reason.forfeit_attack"));
    expect(side).toBeTruthy();
  });

  it("shows both marks once the score is judged", async () => {
    serve((url) => {
      if (url === "/api/rounds/103/") return json(roundDetail(103, { phase: "ended", ended: "2026-01-01T00:10:00Z", end_reason: "time_limit" }));
      if (url.includes("/state/")) return json(sideState(103, { phase: "ended" }));
      if (url.includes("/score/")) return json(judgedScore);
      return undefined;
    });
    render(<Objectives round={103} side="defence" placement="aside-lead" />);
    await screen.findByText(t("r31.objective.responded_in", { mark: t("mark.yes"), seconds: "343" }));
  });
});

function cardTitles(): string[] {
  return [...document.querySelectorAll<HTMLElement>(".dock-card")].filter((card) => !card.hidden).map((card) => card.querySelector(".dock-handle h2")?.textContent ?? "");
}

describe("description card from the first paint (r34 B2)", () => {
  it.each([
    ["attack", RoundAttack, "pvp", "pane.brief_pvp"], ["defence", RoundDefence, "pvp", "pane.brief_pvp"],
    ["attack", RoundAttack, "atk_vs_bot", "pane.brief"], ["defence", RoundDefence, "def_vs_bot", "pane.brief"],
  ] as const)("shows the %s console's description card under its title before any read answers (%s)", async (_side, Page, matchup, title) => {
    rememberMatchup(104, matchup);
    vi.stubGlobal("fetch", vi.fn(never));
    render(<Page params={{ round: "104" }} />);
    expect(cardTitles()).toContain(t(title));
    expect(cardTitles()).not.toContain("");
  });

  it("knows the matchup from the range page before the console opens, so the card never arrives late", async () => {
    serve((url) => {
      if (url.endsWith("/heartbeat/")) return json({ expires_at: "2026-01-01T00:30:00Z" });
      if (url === "/api/problems/" || url.startsWith("/api/bot-steps/")) return json([]);
      if (url === "/api/allocations/905/") return json({ allocation: 905, wargame: "board", slot: 1, ready: true, objective_fallen: false, expires_at: "2026-01-01T00:30:00Z", closed: null, ended_rounds: 0,
        rounds: [{ ...roundDetail(105), problem_title: null }] });
      return undefined;
    });
    history.replaceState(null, "", "/allocations/905");
    render(<RoundLobby params={{ allocation: "905" }} />);
    await waitFor(() => expect(document.body.textContent).toContain("105"));
    cleanup();
    vi.stubGlobal("fetch", vi.fn(never));
    render(<RoundDefence params={{ round: "105" }} />);
    expect(cardTitles()).toEqual([t("pane.objectives"), t("pane.brief_pvp"), t("pane.applied")]);
  });

  it("keeps the matchup across a reload of the console", () => {
    rememberMatchup(106, "pvp");
    forgetRounds();
    vi.stubGlobal("fetch", vi.fn(never));
    render(<RoundAttack params={{ round: "106" }} />);
    expect(cardTitles()).toContain(t("pane.brief_pvp"));
  });
});

describe("result right after a forfeit (r34 B3)", () => {
  it("shows the end reason, the wait, the tables and both buttons at the first paint, before any read answers", () => {
    rememberRound(roundDetail(107) as never);
    rememberAllocation({ allocation: 1007, wargame: "board", slot: 1, ready: true, objective_fallen: false, expires_at: "2026-01-01T00:30:00Z", closed: null, ended_rounds: 0, rounds: [] });
    rememberEndReason(107, "forfeit_attack");
    rememberScore(107, {
      pending: true,
      objectives: { lost: [], kept: [{ key: "board-auth-user-admin", name: "Board admin account" }] },
      free_actions: { by_origin: [{ ip: "5.188.10.10", actions: 3, alerts: 1, refused: 0, cases: 0, case_alerts: 0, case_refused: 0, spent_at: null, spent_by: null }] },
    } as never);
    vi.stubGlobal("fetch", vi.fn(never));
    render(<Result params={{ round: "107" }} />);
    expect(document.querySelector(".hero")?.textContent).toContain(t("end_reason.forfeit_attack"));
    expect(screen.getByText(t("result.next_round"))).toBeTruthy();
    expect(screen.getByText(t("result.debrief"))).toBeTruthy();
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
      objectives: { lost: [], kept: [{ key: "board-auth-user-admin", name: "Board admin account" }] },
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
    expect(screen.getByText(t("r32.score.judge_in", { seconds: 30 }))).toBeTruthy();
  });

  it("shows the right count the moment the judge time arrives, not a count from when the wait first showed", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(Date.parse("2026-01-01T00:00:00Z"));
    const shown = render(<JudgeWait judgeAt={null} />);
    vi.setSystemTime(Date.parse("2026-01-01T00:00:05Z"));
    await act(() => shown.rerender(<JudgeWait judgeAt="2026-01-01T00:00:31Z" />));
    expect(screen.getByText(t("r32.score.judge_in", { seconds: 26 }))).toBeTruthy();
  });
});

describe("ended consoles (r34 B4)", () => {
  it("shows the Kibana pane as a frame holding only the judge line while the round is still ending (r43 R7)", async () => {
    serve((url) => {
      if (url === "/api/rounds/108/") return json(roundDetail(108, { ending: true }));
      if (url.includes("/state/")) return json(sideState(108));
      if (url.includes("/kibana/")) return json({ errors: [{ path: "", code: "round_closed" }] }, 409);
      return undefined;
    });
    render(<Kibana round={108} side="defence" placement="main" />);
    await new Promise((done) => setTimeout(done, 50));
    expect(document.querySelector(".frame-empty")?.textContent).toBe(t("score.pending"));
    expect(document.querySelector("iframe")).toBeNull();
  });

  it.each([["attack", RoundAttack], ["defence", RoundDefence]] as const)("names the end reason in the %s console's header", async (_side, Page) => {
    serve((url) => {
      if (url === "/api/rounds/109/") return json(roundDetail(109, { phase: "ended", ended: "2026-01-01T00:10:00Z", end_reason: "forfeit_defence" }));
      if (url.includes("/state/")) return json(sideState(109, { phase: "ended" }));
      if (url.includes("/score/")) return json(pendingScore);
      return undefined;
    });
    render(<Page params={{ round: "109" }} />);
    await waitFor(() => expect(document.querySelector(".roundbar")?.textContent).toContain(t("end_reason.forfeit_defence")));
  });
});

describe("r34 B5-B11, C2", () => {
  it("lifts only a home tile that opens a range on click (r35 B6)", () => {
    const css = readFileSync(join(__dirname, "theme/components.css"), "utf8");
    expect(css).not.toMatch(/\.tile:hover/);
    expect(css).toMatch(/\.tile-opens:hover/);
  });

  it("gives the debrief's two team columns the same width", () => {
    const css = readFileSync(join(__dirname, "theme/components.css"), "utf8");
    expect(css).toMatch(/\.debrief-timeline table \{[^}]*table-layout: fixed;/);
  });

  it("shows the WAF files in one fixed order whatever order the read gives", () => {
    const one = [{ path: "/etc/nginx/http.conf", text: "" }, { path: "/etc/modsecurity/crs-setup.conf", text: "" }, { path: "/etc/nginx/defence/board.com.conf", text: "" }];
    const other = [one[1]!, one[2]!, one[0]!];
    expect(inFileOrder(one).map((file) => file.path)).toEqual(inFileOrder(other).map((file) => file.path));
  });

  it("shows the site address decoded, the way a browser shows it", () => {
    expect(readableAddress("http://board.com/search/?q=1%27%20OR%20%271%27=%271")).toBe("http://board.com/search/?q=1' OR '1'='1");
    expect(readableAddress("http://board.com/?q=%E0%A4%A")).toBe("http://board.com/?q=%E0%A4%A");
  });

  it("names a site pane row by the site pane, with its origin and alerts", () => {
    const row = { lane: "attack", kind: "free_actions", via: "site", at: "2026-01-01T00:36:26Z", until: "2026-01-01T00:37:18Z", origin: "5.188.10.10", count: 3, alerted_requests: 0,
      actions: [{ method: "GET", path: "/", status: 200 }] };
    const said = rowParts(row);
    expect(said.main).toBe(t("r35.debrief.site_requests", { count: "3" }));
    expect(said.facts.map(([label]) => label)).toContain(t("col.origin_ip"));
  });

  it("lists the rules a command's own requests drew under that command", () => {
    const row = { lane: "attack", kind: "command.run", at: null, command: "curl -s http://board.com/?file=../../etc/passwd", origin: "5.188.10.10", count: 1, alerted_requests: 2,
      matched: [{ rule: "930110", signature: "Path Traversal Attack" }, { rule: "932160", signature: "Remote Command Execution" }] };
    expect(rowParts(row).rules).toEqual([t("r23.debrief.row.alerts_rule", { rule: "930110", signature: "Path Traversal Attack" }), t("r23.debrief.row.alerts_rule", { rule: "932160", signature: "Remote Command Execution" })]);
  });

  it("renders a debrief with rows the backend has not sent before, with no error", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json({ events: [], next: 0 })));
    const debrief = { round: 110, matchup: "pvp", pending: true, steps: {}, card: null, bots: [], objectives: [], score: null,
      timeline: [{ lane: "attack", kind: "free_actions", via: "site", at: "2026-01-01T00:00:00Z", count: 2, actions: [{ method: "GET", path: "/" }] },
        { lane: "attack", kind: "command.run", at: "2026-01-01T00:00:01Z", command: "ls", matched: [null, { rule: 7 }], alerts: [{ rule: "x" }] }] };
    render(<DebriefReport debrief={debrief as never} />);
    expect(screen.getByText(t("r35.debrief.site_requests", { count: "2" }))).toBeTruthy();
    expect(Debrief).toBeTruthy();
  });

  it("lists one problem per title: the published ones and the latest draft, never older drafts", () => {
    const problems = [
      { id: 38, wargame: "board", title: "Defend", published: false }, { id: 43, wargame: "board", title: "Defend", published: false },
      { id: 20, wargame: "corp", title: "Plugin", published: true }, { id: 34, wargame: "corp", title: "Plugin", published: false }, { id: 36, wargame: "corp", title: "Plugin", published: false },
      { id: 16, wargame: "board", title: "Other", published: true },
    ];
    expect(latestPerTitle(problems, null).map((one) => one.id)).toEqual([43, 20, 36, 16]);
    expect(latestPerTitle(problems, 34).map((one) => one.id)).toEqual([43, 20, 34, 36, 16]);
  });
});

describe("coordinator notes on r34 corp rounds", () => {
  it("puts the range in the console's breadcrumb", async () => {
    serve((url) => {
      if (url === "/api/rounds/111/") return json(roundDetail(111));
      if (url.includes("/state/")) return json(sideState(111));
      return undefined;
    });
    render(<RoundDefence params={{ round: "111" }} />);
    await waitFor(() => expect([...document.querySelectorAll(".topnav-crumbs > *:not([aria-hidden])")].map((one) => one.textContent)).toContain(t("allocation.name", { allocation: 1011 })));
  });

  it("counts the seconds while it waits for a free range", () => {
    expect(t("r35.home.waiting_range_elapsed", { seconds: 12 })).toBe("빈 range를 기다리는 중 12초");
  });
});

describe("backend r35 names", () => {
  it("puts each alert row right under the command row it names in for_row, with no time of its own", async () => {
    const { underTheirRows } = await import("./pages/Debrief");
    const rows = [
      { id: "c1", lane: "attack", kind: "command.run", at: "2026-01-01T00:00:01Z", command: "curl one" },
      { id: "c2", lane: "attack", kind: "command.run", at: "2026-01-01T00:00:02Z", command: "curl two" },
      { lane: "defence", kind: "alerts", at: "2026-01-01T00:00:03Z", engine: "waf", count: 1, for_row: "c1" },
      { lane: "defence", kind: "alerts", at: "2026-01-01T00:00:04Z", engine: "waf", count: 2, for_row: "gone" },
    ];
    const placed = underTheirRows(rows);
    expect(placed.map((row) => row.id ?? row.for_row)).toEqual(["c1", "c1", "c2", "gone"]);
    expect(placed[1]?.under).toBe(true);
    expect(placed[3]?.under).toBeUndefined();
  });

  it("writes an old round's forfeit in the one forfeit wording", async () => {
    const { endReasonText } = await import("./pages/roundText");
    expect(endReasonText({ end_reason: "forfeit_attack", ended_by: "", ended_by_role: "" })).toBe(t("end_reason.forfeit_attack"));
    expect(endReasonText({ end_reason: "forfeit_defence", ended_by: "", ended_by_role: "" })).toBe(t("end_reason.forfeit_defence"));
  });
});
