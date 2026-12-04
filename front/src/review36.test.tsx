import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { forgetServerClock } from "./api/serverClock";
import { DebriefReport, underTheirRows } from "./pages/Debrief";
import { Result } from "./pages/Result";
import { RoundAttack } from "./pages/RoundAttack";
import { RoundDefence } from "./pages/RoundDefence";
import { RoundLobby } from "./pages/RoundLobby";
import { Postures } from "./pages/staff/Postures";
import { DeniedRequests, shownCases } from "./panes/RuleBench";
import { appliedOrder, type EngineVersion } from "./panes/RuleVersions";
import { requestPath } from "./panes/Site";
import { UNCHECKED_REREAD_MS, useRereadUntilChecked } from "./panes/Waf";
import { forgetRounds, rememberEndReason, rememberLootTaken, rememberRoundLine } from "./roundMemory";
import { t } from "./strings";
import { Tile } from "./ui";

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

const notFound = () => json({ errors: [{ path: "", code: "not_found" }] }, 404);

async function settle(): Promise<void> {
  for (let turn = 0; turn < 30; turn += 1) await Promise.resolve();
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

const PLAYERS = [
  { side: "attack", client: "human", username: "red-player", bot_name: "", step: "", bot_run: null, left_of_round_s: null },
  { side: "defence", client: "human", username: "blue-player", bot_name: "", step: "", bot_run: null, left_of_round_s: null },
];

type ConsoleState = "waiting" | "running" | "ending" | "ended";
type Seat = "opener" | "joiner";

const LATER = new Date(Date.now() + 3_600_000).toISOString();

function roundOf(round: number, state: ConsoleState, seat: Seat) {
  const phase = state === "waiting" ? "starting" : state === "ended" ? "ended" : "running";
  return {
    round, allocation: 960, wargame: "board", problem: null, matchup: "pvp", phase, ending: state === "ending", players: PLAYERS,
    started: state === "waiting" ? null : "2026-01-01T00:00:00Z", ends_at: state === "waiting" ? null : LATER,
    ended: state === "ended" ? "2026-01-01T00:10:00Z" : null, end_reason: state === "ended" ? "time_limit" : "",
    ended_by: "", ended_by_role: "", operated: seat === "opener", judge_at: state === "ended" ? LATER : null,
  };
}

function sideStateOf(round: number, state: ConsoleState) {
  const phase = state === "waiting" ? "starting" : state === "ended" ? "ended" : "running";
  return {
    round, matchup: "pvp", phase, started: null, ends_at: null, end_reason: "",
    brief: { title: "Board", summary: "", body: "" }, target: { public_url: "http://board.com/", hosts: ["board.com"] },
    objectives: state === "waiting" ? [] : [{ key: "a", name: "Objective A", state: "kept", seen: null }],
    origins: [], remaining: { origin: "5.188.10.10", left: 3, total: 5, spent: [] }, takes_loot: true,
    ids: { version: 1 }, waf: { version: 1 }, alerts_total: 0,
    mistakes: { counted: true, allowed: 3, left: 3, made: [] },
  };
}

const pendingScore = { pending: true, objectives: { lost: [], kept: [{ key: "a", name: "Objective A" }] }, free_actions: { by_origin: [] }, mistakes: [] };

function answerFor(round: number, state: ConsoleState, seat: Seat) {
  return (url: string): Response => {
    if (url.includes("/events/")) return json({ events: [], next: 0 });
    if (url === `/api/rounds/${round}/`) return json(roundOf(round, state, seat));
    if (url.includes("/state/")) return json(sideStateOf(round, state));
    if (url.includes("/score/")) return state === "ended" ? json(pendingScore) : json({ errors: [{ path: "", code: "round_running" }] }, 409);
    if (url.includes("/versions/")) return json([{ version: 1, applied_at: "2026-01-01T00:00:00Z", tested: null, same_as_tested: true, sha: "a", source: "setup" }]);
    return notFound();
  };
}

function serveAfter(gate: Promise<void>, answer: (url: string) => Response) {
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    await gate;
    return answer(String(input));
  }));
}

function primeAsTheAppDoes(round: number, state: ConsoleState, seat: Seat) {
  const shown = roundOf(round, state, seat);
  const line = { round, phase: shown.phase as "starting" | "running" | "ended", matchup: "pvp", wargame: "board", ending: shown.ending, players: shown.players as never };
  rememberRoundLine(seat === "opener" ? { ...line, allocation: 960, operated: true } : line);
  rememberLootTaken("board", true);
}

interface Layout {
  header: string[];
  cards: string[];
  rail: string[];
  crumbs: string[];
}

function layoutNow(): Layout {
  const main = document.querySelector("main.app-main");
  const header = [...(main?.children ?? [])].filter((child) => !child.classList.contains("console")).map((child) => child.className);
  const cards = [...document.querySelectorAll<HTMLElement>(".dock-card")].filter((card) => !card.hidden).map((card) => card.querySelector(".dock-handle h2")?.textContent ?? "");
  const rail = [...document.querySelectorAll(".rail-btn")].map((button) => button.textContent ?? "");
  const crumbs = [...document.querySelectorAll(".topnav-crumbs > *")].map((crumb) => crumb.textContent ?? "");
  return { header, cards, rail, crumbs };
}

const STATES: ConsoleState[] = ["waiting", "running", "ending", "ended"];
const SEATS: Seat[] = ["opener", "joiner"];
const PAGES = [["red", RoundAttack], ["blue", RoundDefence]] as const;

describe("one layout from the first paint to the settled paint (r35 B1-B3)", () => {
  const cases = STATES.flatMap((state) => SEATS.flatMap((seat) => PAGES.map(([team, Page]) => [state, seat, team, Page] as const)));

  it.each(cases)("%s console, %s, %s team", async (state, seat, _team, Page) => {
    const round = 3600 + STATES.indexOf(state) * 10 + SEATS.indexOf(seat) * 2 + (Page === RoundAttack ? 0 : 1);
    primeAsTheAppDoes(round, state, seat);
    let open!: () => void;
    serveAfter(new Promise<void>((done) => { open = done; }), answerFor(round, state, seat));
    render(<Page params={{ round: String(round) }} />);
    const first = layoutNow();
    await act(async () => {
      open();
      await settle();
    });
    await waitFor(() => expect(document.querySelector(".roundbar")?.textContent).toContain(Page === RoundAttack ? "blue-player" : "red-player"));
    await act(settle);
    const settled = layoutNow();
    expect(settled.header).toEqual(first.header);
    expect(settled.cards).toEqual(first.cards);
    expect(settled.rail).toEqual(first.rail);
    if (seat === "opener") expect(settled.crumbs).toEqual(first.crumbs);
    expect(settled.crumbs).toContain(t("allocation.name", { allocation: 960 }));
    expect(settled.header).toEqual(["roundbar"]);
    if (state === "waiting") expect(settled.cards).not.toContain(t("pane.objectives"));
    else expect(settled.cards).toContain(t("pane.objectives"));
  });

  it("links the range step for the opener and names it without a link for the joiner, who cannot open the range page", async () => {
    let open!: () => void;
    serveAfter(new Promise<void>((done) => { open = done; }), answerFor(3700, "running", "joiner"));
    render(<RoundDefence params={{ round: "3700" }} />);
    await act(async () => {
      open();
      await settle();
    });
    await waitFor(() => expect(document.querySelector(".topnav-crumbs")?.textContent).toContain(t("allocation.name", { allocation: 960 })));
    expect([...document.querySelectorAll(".topnav-crumbs a")].map((link) => link.textContent)).not.toContain(t("allocation.name", { allocation: 960 }));
  });

  it("names the time-out in the header the moment the result button shows", async () => {
    const round = 3701;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === `/api/rounds/${round}/`) return json({ ...roundOf(round, "running", "opener"), ends_at: "2020-01-01T00:00:00Z" });
      return answerFor(round, "running", "opener")(url);
    }));
    render(<RoundDefence params={{ round: String(round) }} />);
    await waitFor(() => expect(screen.getByText(t("round.see_result"))).toBeTruthy());
    expect(document.querySelector(".roundbar")?.textContent).toContain(t("end_reason.time_limit"));
  });

  it("holds the result button back until the end reason is known", async () => {
    const round = 3702;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => answerFor(round, "ending", "opener")(String(input))));
    render(<RoundDefence params={{ round: String(round) }} />);
    await waitFor(() => expect(document.querySelector(".roundbar")?.textContent).toContain(t("phase.ending")));
    expect(screen.queryByText(t("round.see_result"))).toBeNull();
  });

  it("keeps the remaining chances in the round bar, so the page does not jump when the round ends", async () => {
    const round = 3703;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => answerFor(round, "running", "opener")(String(input))));
    render(<RoundDefence params={{ round: String(round) }} />);
    await waitFor(() => expect(document.querySelector(".roundbar")?.textContent).toContain(t("mistakes.left", { left: 3, allowed: 3 })));
    expect(document.querySelector(".banner")).toBeNull();
  });
});

describe("result right after a forfeit (r35 B4)", () => {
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

describe("r35 B5-B10", () => {
  const version = (engine: "waf" | "ids", at: string, source: "setup" | "console", number = 1): EngineVersion =>
    ({ engine, version: number, applied_at: at, tested: null, same_as_tested: true, sha: "a", source });

  it("lists the applied versions in one order however the reads come back (B5)", () => {
    const one = [version("ids", "2026-01-01T00:00:00.400Z", "setup"), version("waf", "2026-01-01T00:00:00.100Z", "setup"), version("waf", "2026-01-01T00:05:00Z", "console", 2)];
    const other = [one[1]!, one[2]!, one[0]!];
    const names = (rows: EngineVersion[]) => rows.map((row) => `${row.engine}${row.version}`);
    expect(names(appliedOrder(one))).toEqual(["waf2", "waf1", "ids1"]);
    expect(names(appliedOrder(other))).toEqual(names(appliedOrder(one)));
  });

  it("opens the range when the tile itself is clicked, not only its button (B6)", () => {
    const opened = vi.fn();
    render(<Tile icon="flag" title="Tile" onOpen={opened} action={<button type="button">go</button>} />);
    fireEvent.click(document.querySelector(".tile-title")!);
    expect(opened).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByText("go"));
    expect(opened).toHaveBeenCalledTimes(1);
  });

  it("shows no start button while a seat is empty (B7)", async () => {
    const lineWith = (players: unknown[]) => ({ round: 3706, wargame: "board", problem: null, problem_title: null, matchup: "pvp", phase: "created", ending: false, players });
    let players: unknown[] = [PLAYERS[0], { ...PLAYERS[1], username: null }];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url.endsWith("/heartbeat/")) return json({ expires_at: LATER });
      if (url === "/api/problems/" || url.startsWith("/api/bot-steps/")) return json([]);
      if (url === "/api/allocations/961/") return json({ allocation: 961, wargame: "board", slot: 1, ready: true, objective_fallen: false, expires_at: LATER, closed: null, ended_rounds: 0, objectives: [], rounds: [lineWith(players)] });
      return notFound();
    }));
    history.replaceState(null, "", "/allocations/961");
    const shown = render(<RoundLobby params={{ allocation: "961" }} />);
    await waitFor(() => expect(document.body.textContent).toContain(t("r25.lobby.discard")));
    expect(screen.queryByRole("button", { name: t("lobby.start") })).toBeNull();
    cleanup();
    shown.unmount();
    players = PLAYERS;
    render(<RoundLobby params={{ allocation: "961" }} />);
    await screen.findByRole("button", { name: t("lobby.start") });
  });

  it("writes every next-IP row in one weight and the round end row from the left like the others (B8, B9)", () => {
    const rows = [
      { lane: "both", kind: "origin.switched", at: "2026-01-01T00:01:00Z", ip: "1.128.0.10", by: "deny" },
      { lane: "attack", kind: "origin.switched", at: "2026-01-01T00:02:00Z", ip: "1.128.0.11" },
      { lane: "both", kind: "round.ended", at: "2026-01-01T00:03:00Z", reason: "forfeit_attack" },
    ];
    render(<DebriefReport debrief={{ round: 1, matchup: "pvp", pending: false, steps: {}, timeline: rows, objectives: [], bots: [], card: null, score: null } as never} />);
    const next = [...document.querySelectorAll(".debrief-timeline td *")].filter((node) => node.children.length === 0 && (node.textContent ?? "").includes("1.128.0.1"));
    expect(next.length).toBe(2);
    expect(new Set(next.map((node) => node.className.includes("strong") || node.tagName === "B" || node.tagName === "STRONG"))).toEqual(new Set([false]));
    expect(document.querySelector(".lane-shared")).toBeNull();
  });

  it("drops the postures card title that repeats the page title (B10)", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => (String(input).includes("/events/") ? json({ events: [], next: 0 }) : json([]))));
    render(<Postures params={{}} />);
    await settle();
    const titles = [...document.querySelectorAll("h1, h2")].map((node) => node.textContent);
    expect(titles.filter((title) => title === t("page.staff.postures"))).toHaveLength(1);
  });
});

describe("backend r36 wiring", () => {
  it("shows a decoded request path as it arrives, without encoding it again (A3)", () => {
    expect(requestPath("http://board.com/search/?q=모니터 받침대")).toBe("/search/?q=모니터 받침대");
    expect(requestPath("http://board.com")).toBe("/");
  });

  it("puts a site pane alert row under the site pane row it names (A4)", () => {
    const rows = [
      { id: "s1", lane: "attack", kind: "free_actions", via: "site_pane", at: "2026-01-01T00:00:01Z", count: 1, actions: [] },
      { lane: "attack", kind: "command.run", id: "c1", at: "2026-01-01T00:00:02Z", command: "curl http://board.com/" },
      { lane: "defence", kind: "alerts", at: "2026-01-01T00:00:05Z", engine: "waf", count: 1, for_row: "s1" },
    ];
    expect(underTheirRows(rows as never).map((row) => (row as { id?: string; for_row?: string }).id ?? (row as { for_row?: string }).for_row)).toEqual(["s1", "s1", "c1"]);
  });

  it("keeps the deny row out of the attack cases, below the table (A5)", () => {
    const attack = { case: "a1", title: "A1", malicious: true, sent: true, denied: false, refused: true, alerted: false, alerts: [], corroborated: null, recorded_run: false };
    expect(shownCases([attack, { ...attack, case: "a2" }] as never).map((row) => row.case)).toEqual(["a1", "a2"]);
    render(<DeniedRequests result={{ attacker_requests: { replayed: 0, refused: 0, tool_runs: 0, origin_denied: 1 } } as never} />);
    expect(screen.getByText(t("r31.rule_test.denied_requests", { count: "1" }))).toBeTruthy();
  });

  it("reads the WAF files again a second later while the disk read is behind (WAF)", () => {
    vi.useFakeTimers();
    const reread = vi.fn();
    function Reader({ read }: { read: { checked: boolean } }) {
      useRereadUntilChecked(read, false, reread);
      return null;
    }
    const shown = render(<Reader read={{ checked: false }} />);
    vi.advanceTimersByTime(UNCHECKED_REREAD_MS);
    expect(reread).toHaveBeenCalledTimes(1);
    shown.rerender(<Reader read={{ checked: true }} />);
    vi.advanceTimersByTime(UNCHECKED_REREAD_MS * 3);
    expect(reread).toHaveBeenCalledTimes(1);
  });
});
