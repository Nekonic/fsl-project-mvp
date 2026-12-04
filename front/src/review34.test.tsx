import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { cleanup, render, screen, waitFor } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import table from "@strings/console.json";
import { Debrief, freeActionLines } from "./pages/Debrief";
import { Result } from "./pages/Result";
import { RoundAttack } from "./pages/RoundAttack";
import { RoundDefence } from "./pages/RoundDefence";
import { RoundLobby } from "./pages/RoundLobby";
import { endReasonText } from "./pages/roundText";
import { rangeAskKey } from "./pages/rangeAsk";
import { Kibana } from "./panes/Kibana";
import { Objectives } from "./panes/Objectives";
import { Origins } from "./panes/Origins";
import { homeCrumb } from "./nav";
import { t } from "./strings";

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

const notFound = () => json({ errors: [{ path: "", code: "not_found" }] }, 404);

async function settle(): Promise<void> {
  for (let turn = 0; turn < 20; turn += 1) await Promise.resolve();
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  try {
    localStorage.clear();
  } catch {
    return;
  }
  history.replaceState(null, "", "/");
});

function shownCardTitles(): string[] {
  return [...document.querySelectorAll<HTMLElement>(".dock-card")].filter((card) => !card.hidden).map((card) => card.querySelector(".dock-handle h2")?.textContent ?? "");
}

const pvpState = (round: number) => ({
  round, matchup: "pvp", phase: "running", started: null, ends_at: null, end_reason: "",
  brief: { title: "Board", summary: "", body: "" }, target: { public_url: "http://board.com/", hosts: ["board.com"] },
  objectives: [{ key: "a", name: "Objective A", state: "kept", seen: null }], origins: [], remaining: { origin: null, left: 0, total: 0, spent: [] }, takes_loot: false,
});

describe("description card title from the first paint (r33 B1)", () => {
  it.each([["attack", RoundAttack], ["defence", RoundDefence]] as const)("never shows the %s console's description card under another or an empty title", async (side, Page) => {
    let answer: (value: Response) => void = () => undefined;
    const state = new Promise<Response>((resolve) => { answer = resolve; });
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === `/api/rounds/61/${side}/state/`) return state;
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url === "/api/rounds/61/") return json({ round: 61, allocation: 1, wargame: "board", problem: null, matchup: "pvp", phase: "running", ending: false, players: [], started: null, ends_at: null, ended: null, end_reason: "", operated: true });
      return notFound();
    }));
    render(<Page params={{ round: "61" }} />);
    await settle();
    const seen = new Set(shownCardTitles());
    expect(seen.has(t("pane.brief"))).toBe(false);
    expect(seen.has("")).toBe(false);
    answer(json(pvpState(61)));
    await waitFor(() => expect(shownCardTitles()).toContain(t("pane.brief_pvp")));
    expect(shownCardTitles()).not.toContain(t("pane.brief"));
  });
});

describe("description card without the objectives list (r33 B3)", () => {
  it("leaves the objectives to the objectives card", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/rounds/62/attack/state/") return json(pvpState(62));
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url === "/api/rounds/62/") return json({ round: 62, allocation: 1, wargame: "board", problem: null, matchup: "pvp", phase: "running", ending: false, players: [], started: null, ends_at: null, ended: null, end_reason: "", operated: true });
      return notFound();
    }));
    render(<RoundAttack params={{ round: "62" }} />);
    await waitFor(() => expect(shownCardTitles()).toContain(t("pane.brief_pvp")));
    const brief = [...document.querySelectorAll<HTMLElement>(".dock-card")].find((card) => card.getAttribute("aria-label") === t("pane.brief_pvp"));
    expect(brief?.textContent).not.toContain("Objective A");
  });
});

describe("debrief rows (r33 B4, B5)", () => {
  it("puts each cell of a long debrief row at the top", () => {
    const css = readFileSync(join(__dirname, "theme/components.css"), "utf8");
    expect(css).toMatch(/\.table-compact td \{[^}]*vertical-align: top;/);
  });

  it("counts the requests not listed under each command, not under the origin", () => {
    const row = { lane: "attack", kind: "free_actions", at: null, count: 1305, actions: [
      { command: "sqlmap -u http://board.com/search/?q=1 --dump", requests: [{ method: "GET", path: "/search/", query: "q=1", status: 200 }], rest: 1299 },
      { command: "curl -s http://board.com/", requests: [{ method: "GET", path: "/", status: 200 }], request_count: 5 },
    ] };
    expect(freeActionLines(row).map((line) => [line.text, Boolean(line.nested)])).toEqual([
      ["sqlmap -u http://board.com/search/?q=1 --dump", false], ["GET /search/?q=1 200", true], [t("r33.debrief.more_actions", { count: "1,299" }), true],
      ["curl -s http://board.com/", false], ["GET / 200", true], [t("r33.debrief.more_actions", { count: "4" }), true],
    ]);
  });

  it("titles a typed command's row with the command, its own requests under it and the rest counted", async () => {
    const { rowParts } = await import("./pages/Debrief");
    const row = { lane: "attack", kind: "command.run", at: null, command: "clear; sqlmap -u http://board.com/ --dump | tail -30", tool: "sqlmap", origin: "181.8.0.10", count: 1300, alerted_requests: 3, blocked: 0,
      actions: [{ at: null, method: "GET", path: "/search/?q=1", status: 200 }, { at: null, method: "GET", path: "/search/?q=1%27", status: 500 }], rest: 1298 };
    const said = rowParts(row);
    expect(said.main).toBe("clear; sqlmap -u http://board.com/ --dump | tail -30");
    expect(said.facts.map(([label]) => label)).toContain(t("r32.debrief.fact.requests"));
    expect(freeActionLines(row).map((line) => line.text)).toEqual(["GET /search/?q=1 200", "GET /search/?q=1%27 500", t("r33.debrief.more_actions", { count: "1,298" })]);
    expect(rowParts({ lane: "attack", kind: "command.run", at: null, command: "ls -la" }).main).toBe("ls -la");
  });

  it.each(["case", "tool.started", "free_actions"])("lists the %s row's requests and counts the rest from rest", (kind) => {
    const row = { lane: "attack", kind, at: null, case: "c", tool: "sqlmap", run: 1, count: 7, rest: 5, actions: [{ at: null, method: "GET", path: "/", status: 200 }, { at: null, method: "POST", path: "/login/", status: 403 }] };
    expect(freeActionLines(row).map((line) => line.text)).toEqual(["GET / 200", "POST /login/ 403", t("r33.debrief.more_actions", { count: "5" })]);
  });

  it("puts the achieved mark on the objective row only, not on the row that took it", async () => {
    const { DebriefReport } = await import("./pages/Debrief");
    const debrief = { round: 74, matchup: "pvp", pending: false, steps: {}, card: null, bots: [], objectives: [{ key: "k1", name: "Accounts", detected: true, responded: false, response_seconds: null }],
      timeline: [{ id: "loot1", lane: "attack", kind: "loot.submitted", at: "2026-01-01T00:01:00Z" }, { lane: "both", kind: "objective.lost", at: "2026-01-01T00:01:00Z", key: "k1", name: "Accounts", taken_by: "loot1", taken_with: [{ key: "k1", name: "Accounts" }] }],
      score: null };
    vi.stubGlobal("fetch", vi.fn(async () => json({ events: [], next: 0 })));
    render(<DebriefReport debrief={debrief as never} />);
    expect(screen.getByText(t("debrief.row.loot.submitted"))).toBeTruthy();
    expect(screen.getAllByText((text) => text.includes("Accounts")).length).toBeGreaterThan(0);
    expect(document.body.textContent).not.toContain("Accounts 달성");
  });

  it("names a loot submission row, never by its code", async () => {
    const { rowText } = await import("./pages/Debrief");
    expect(rowText({ lane: "attack", kind: "loot.submitted", at: null })).toBe(t("debrief.row.loot.submitted"));
  });
});

const LEARNER_DIRS = ["pages", "panes", "console", "shell", "ui"];
const STAFF_PATH = new RegExp("[/]staff[/]");

function sourcesUnder(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return sourcesUnder(path);
    return /\.tsx?$/.test(name) && !/\.test\.tsx?$/.test(name) ? [path] : [];
  });
}

describe("no middle dot on a learner screen (r33 B6)", () => {
  it("keeps the middle dot out of every string a learner reads", () => {
    const staffOnly = (key: string) => key.startsWith("staff.") || key.startsWith("r18.staff.") || key.startsWith("range.");
    expect(Object.entries(table as Record<string, string>).filter(([key, text]) => !staffOnly(key) && text.includes("·")).map(([key]) => key)).toEqual([]);
  });

  it("joins no learner screen's parts with a middle dot in the code", () => {
    const files = [...LEARNER_DIRS.flatMap((dir) => sourcesUnder(join(__dirname, dir))), join(__dirname, "botRun.ts")].filter((path) => !STAFF_PATH.test(path));
    expect(files.filter((path) => readFileSync(path, "utf8").includes("·")).map((path) => path.slice(__dirname.length + 1))).toEqual([]);
  });

  it("shows the current IP, its region and each lost IP's parts with no middle dot", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      return json({ round: 8, phase: "running", objectives: [], takes_loot: false,
        origins: [{ id: "ru-1", label: "RU", ip: "5.188.10.10", spent_at: "2026-01-01T00:00:00Z", spent_by: "deny" }, { id: "cn-1", label: "CN", ip: "1.2.3.4", spent_at: null, spent_by: "" }],
        remaining: { left: 1, total: 2, origin: { ip: "1.2.3.4", label: "CN" } } });
    }));
    render(<Origins round={8} side="attack" placement="aside-lead" />);
    await screen.findByText("5.188.10.10");
    expect(document.body.textContent).not.toContain("·");
  });

  it("writes the elapsed seconds with no middle dot", () => {
    expect(t("r20.rules.testing_elapsed", { seconds: 15 })).toBe("룰 테스트 중 15초");
    expect(t("r21.rules.applying_elapsed", { seconds: 1 })).toBe("적용 중 1초");
    expect(t("r33.lobby.starting_elapsed", { seconds: 3 })).toBe("시작하는 중 3초");
  });
});

const endedRound = (round: number, matchup: string) => ({ round, allocation: 967, wargame: "corp", problem: null, matchup, phase: "ended", ending: false, players: [],
  started: null, ends_at: null, ended: "2026-01-01T00:10:00Z", end_reason: "forfeit_attack", ended_by: "red", ended_by_role: "opener", operated: true, judge_at: null });
const score = { pending: true, objectives: { lost: [], kept: [], weighted: 0 }, free_actions: { by_origin: [] }, mistakes: null };

function heroIcon(): [string | null | undefined, string | null | undefined] {
  const icon = document.querySelector(".hero-icon");
  return [icon?.querySelector("svg")?.getAttribute("data-icon"), icon?.getAttribute("data-tone")];
}

function crumbs(): string[] {
  return [...document.querySelectorAll(".topnav-crumbs > *:not([aria-hidden])")].map((one) => one.textContent ?? "");
}

describe("one icon per matchup and one breadcrumb pattern (r33 B7, B8)", () => {
  function answering(matchup: string) {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url === "/api/rounds/71/") return json(endedRound(71, matchup));
      if (url === "/api/rounds/71/score/") return json(score);
      if (url === "/api/rounds/71/debrief/") return json({ round: 71, matchup, pending: true, steps: {}, card: null, bots: [], objectives: [], timeline: [], score: null });
      if (url === "/api/allocations/967/") return json({ allocation: 967, wargame: "corp", slot: 1, ready: true, objective_fallen: false, expires_at: "2026-01-01T00:30:00Z", closed: null, ended_rounds: 1, rounds: [{ ...endedRound(71, matchup), problem_title: null }] });
      if (url.startsWith("/api/problems/") || url.startsWith("/api/bot-steps/")) return json([]);
      return notFound();
    }));
  }

  it.each([["pvp", "flag", "red"], ["def_vs_bot", "shield", "blue"], ["atk_vs_bot", "swords", "red"]])("shows %s with one icon on the range, the result and the debrief", async (matchup, icon, tone) => {
    answering(matchup);
    const seen: Array<[unknown, unknown]> = [];
    history.replaceState(null, "", `/allocations/967?matchup=${matchup}`);
    render(<RoundLobby params={{ allocation: "967" }} />);
    await waitFor(() => expect(document.querySelector(".hero-icon")).toBeTruthy());
    seen.push(heroIcon());
    cleanup();
    render(<Result params={{ round: "71" }} />);
    await waitFor(() => expect(document.querySelector(".hero-icon")).toBeTruthy());
    seen.push(heroIcon());
    expect(crumbs()).toEqual([t(homeCrumb), t("allocation.name", { allocation: 967 }), t("result.crumb")]);
    cleanup();
    render(<Debrief params={{ round: "71" }} />);
    await waitFor(() => expect(document.querySelector(".hero-icon")).toBeTruthy());
    seen.push(heroIcon());
    await waitFor(() => expect(crumbs()).toEqual([t(homeCrumb), t("allocation.name", { allocation: 967 }), t("result.crumb"), t("page.debrief")]));
    expect(seen).toEqual([[icon, tone], [icon, tone], [icon, tone]]);
  });
});

describe("one wording for a forfeit (r33 C3)", () => {
  it("writes a forfeit by its reason alone, whoever pressed it", () => {
    expect(endReasonText({ end_reason: "forfeit_attack", ended_by: "red", ended_by_role: "opener" })).toBe(t("end_reason.forfeit_attack"));
  });
});

describe("range page reloaded with no query (round 1007)", () => {
  it("keeps the range's matchup from what the learner chose before and never falls back to 1:1", async () => {
    localStorage.setItem(rangeAskKey(968), JSON.stringify({ problem: 16, matchup: "def_vs_bot" }));
    history.replaceState(null, "", "/allocations/968");
    let problemsAnswer: (value: Response) => void = () => undefined;
    const problems = new Promise<Response>((resolve) => { problemsAnswer = resolve; });
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url.endsWith("/heartbeat/")) return json({ expires_at: "2026-01-01T00:30:00Z" });
      if (url === "/api/problems/") return problems;
      if (url.startsWith("/api/bot-steps/")) return json([{ id: "2", attack: { pace: 1 }, defence: { pace: 1 } }]);
      if (url === "/api/allocations/968/") return json({ allocation: 968, wargame: "board", slot: 1, ready: true, objective_fallen: false, expires_at: "2026-01-01T00:30:00Z", closed: null, ended_rounds: 0, rounds: [] });
      return notFound();
    }));
    render(<RoundLobby params={{ allocation: "968" }} />);
    await waitFor(() => expect(new URLSearchParams(location.search).get("matchup")).toBe("def_vs_bot"));
    expect(new URLSearchParams(location.search).get("problem")).toBe("16");
    expect(screen.queryByText(t("lobby.create_submit"))).toBeNull();
    expect(heroIcon()[0]).toBe("shield");
    problemsAnswer(json([{ id: 16, wargame: "board", title: "Problem", side: "defence", matchups: ["def_vs_bot"], bot_steps: ["2"], published: true }]));
    await screen.findByText(t("lobby.create_submit"));
    expect(document.querySelector<HTMLInputElement>("input[name=matchup][value=def_vs_bot]")?.checked).toBe(true);
  });
});

describe("ended console while the judge is pending (round 1007)", () => {
  it.each(["aside", "aside-lead", "main"] as const)("keeps the achieved mark on the %s objective cards and shows no detection mark until the result is judged (r36 B1)", async (placement) => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url.includes("/score/")) return json(score);
      return json({ phase: "ended", objectives: [{ key: "a", name: "Objective A", state: "lost", seen: true }, { key: "b", name: "Objective B", state: "kept", seen: null }] });
    }));
    render(<Objectives round={72} side="defence" placement={placement} />);
    await screen.findByText("Objective A");
    await settle();
    expect(document.body.textContent).toContain(t("objective.lost.defence"));
    expect(document.body.textContent).toContain(t("objective.kept.defence"));
    expect(document.querySelector(".objective-marks")?.textContent).not.toContain(t("r24.objective.detected", { mark: t("mark.yes") }));
  });

  it("shows an ended Kibana pane as a frame holding only the judge line (r43 R7)", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      return json({ phase: "ended", objectives: [] });
    }));
    render(<Kibana round={73} side="defence" placement="main" />);
    await new Promise((done) => setTimeout(done, 50));
    expect(document.querySelector(".frame-empty")?.textContent).toBe(t("score.pending"));
    expect(document.querySelector("iframe")).toBeNull();
  });
});
