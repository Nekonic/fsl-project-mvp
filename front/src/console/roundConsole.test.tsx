import { act, cleanup, render, screen, waitFor } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { RoundAttack } from "../pages/RoundAttack";
import { RoundDefence } from "../pages/RoundDefence";
import { RoundLobby } from "../pages/RoundLobby";
import { Kibana } from "../panes/Kibana";
import { Objectives } from "../panes/Objectives";
import { t } from "../strings";
import { forgetServerClock } from "../api/serverClock";
import { forgetRounds, rememberedEndReason, rememberLootTaken, rememberMatchup, rememberRound, rememberRoundLine } from "../roundMemory";
import { useResource } from "../api/hooks";
import { useEndReasonHeard } from "./roundOver";
import { RoundHeader } from "./RoundHeader";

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

async function settle(): Promise<void> {
  for (let turn = 0; turn < 30; turn += 1) await Promise.resolve();
}

function shownCardTitles(): string[] {
  return [...document.querySelectorAll<HTMLElement>(".dock-card")].filter((card) => !card.hidden).map((card) => card.querySelector(".dock-handle h2")?.textContent ?? "");
}

const pvpState = (round: number) => ({
  round, matchup: "pvp", phase: "running", started: null, ends_at: null, end_reason: "",
  brief: { title: "Board", summary: "", body: "" }, target: { public_url: "http://board.fsl.aps.or.kr/", hosts: ["board.fsl.aps.or.kr"] },
  objectives: [{ key: "a", name: "Objective A", state: "kept", seen: null }], origins: [], remaining: { origin: null, left: 0, total: 0, spent: [] }, takes_loot: false,
});

const pendingEmptyScore = { pending: true, objectives: { lost: [], kept: [], weighted: 0 }, free_actions: { by_origin: [] }, mistakes: null };

const running = () => json({ errors: [{ path: "", code: "round_running" }] }, 409);

const never = () => new Promise<Response>(() => undefined);

const roundDetail = (round: number, more: Record<string, unknown> = {}) => ({
  round, allocation: 900 + round, wargame: "board", problem: null, matchup: "pvp", phase: "running", ending: false, players: [],
  started: "2026-01-01T00:00:00Z", ends_at: null, ended: null, end_reason: "", ended_by: "", ended_by_role: "", operated: true, judge_at: null, ...more,
});

const sideState = (round: number, more: Record<string, unknown> = {}) => ({
  round, matchup: "pvp", phase: "running", started: null, ends_at: null, end_reason: "",
  brief: { title: "Board", summary: "", body: "" }, target: { public_url: "http://board.fsl.aps.or.kr/", hosts: ["board.fsl.aps.or.kr"] },
  objectives: [{ key: "a", name: "Objective A", state: "lost", seen: true }, { key: "b", name: "Objective B", state: "kept", seen: null }],
  origins: [], remaining: { origin: null, left: 0, total: 0, spent: [] }, takes_loot: false, ...more,
});

const judgedScore = { pending: false, objectives: { lost: [{ key: "a", name: "Objective A", detected: true, responded: true, penalty: false, response_seconds: 343, difficulty: 1 }], kept: [{ key: "b", name: "Objective B" }], weighted: 0 }, free_actions: { by_origin: [] }, mistakes: [] };

const pendingScore = { ...judgedScore, pending: true };

const MARK_WORDS = () => [t("objective.lost"), "343"];

function shownMarks(): string[] {
  const text = document.body.textContent ?? "";
  return MARK_WORDS().filter((word) => text.includes(word));
}

const JUDGED_WORDS = () => [
  ...["mark.yes", "mark.no"].flatMap((mark) => [t("objective.detected", { mark: t(mark as "mark.yes") }), t("objective.responded", { mark: t(mark as "mark.yes") })]),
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

function cardTitles(): string[] {
  return [...document.querySelectorAll<HTMLElement>(".dock-card")].filter((card) => !card.hidden).map((card) => card.querySelector(".dock-handle h2")?.textContent ?? "");
}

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
    round, allocation: 960, wargame: "board", problem: null, matchup: "pvp", phase, ending: state === "ending", players: HUMAN_PLAYERS,
    started: state === "waiting" ? null : "2026-01-01T00:00:00Z", ends_at: state === "waiting" ? null : LATER,
    ended: state === "ended" ? "2026-01-01T00:10:00Z" : null, end_reason: state === "ended" ? "time_limit" : "",
    ended_by: "", ended_by_role: "", operated: seat === "opener", judge_at: state === "ended" ? LATER : null,
  };
}

function sideStateOf(round: number, state: ConsoleState) {
  const phase = state === "waiting" ? "starting" : state === "ended" ? "ended" : "running";
  return {
    round, matchup: "pvp", phase, started: null, ends_at: null, end_reason: "",
    brief: { title: "Board", summary: "", body: "" }, target: { public_url: "http://board.fsl.aps.or.kr/", hosts: ["board.fsl.aps.or.kr"] },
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

function answer(route: (url: string) => unknown) {
  return vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    const body = url.includes("/events/") ? { events: [], next: 0 } : route(url);
    return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
  });
}

describe("the description card's title from the first paint", () => {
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

describe("the description card without the objectives list", () => {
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

describe("ended console while the judge is pending (round 1007)", () => {
  it.each(["aside", "aside-lead", "main"] as const)("keeps the 탈취됨 mark on the %s objective cards and shows no detection mark until the result is judged", async (placement) => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url.includes("/score/")) return json(pendingEmptyScore);
      return json({ phase: "ended", objectives: [{ key: "a", name: "Objective A", state: "lost", seen: true }, { key: "b", name: "Objective B", state: "kept", seen: null }] });
    }));
    render(<Objectives round={72} side="defence" placement={placement} />);
    await screen.findByText("Objective A");
    await settle();
    expect(document.body.textContent).toContain(t("objective.lost"));
    expect([...document.querySelectorAll(".objective-line:not(.is-lost) .objective-head")].map((head) => head.textContent)).toEqual(["Objective B"]);
    expect(document.querySelector(".objective-marks")?.textContent).not.toContain(t("objective.detected", { mark: t("mark.yes") }));
  });

  it("shows an ended Kibana pane as a frame holding only the judge line", async () => {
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

describe("achieved marks kept and no detection or response mark while the result is not judged", () => {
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
    "%s: %s %s card keeps the 탈취됨 mark only", async (_name, side, placement, answer) => {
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
    await screen.findByText(t("objective.responded_in", { mark: t("mark.yes"), seconds: "343" }));
  });
});

describe("description card from the first paint", () => {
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
      if (url === "/api/problems/" || url.startsWith("/api/bot-steps/") || url.startsWith("/api/accounts/")) return json([]);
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

describe("ended consoles", () => {
  it("shows the Kibana pane as a frame holding only the judge line while the round is still ending", async () => {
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

describe("the console's breadcrumb", () => {
  it("puts the range in the console's breadcrumb", async () => {
    serve((url) => {
      if (url === "/api/rounds/111/") return json(roundDetail(111));
      if (url.includes("/state/")) return json(sideState(111));
      return undefined;
    });
    render(<RoundDefence params={{ round: "111" }} />);
    await waitFor(() => expect([...document.querySelectorAll(".topnav-crumbs > *:not([aria-hidden])")].map((one) => one.textContent)).toContain(t("allocation.name", { allocation: 1011 })));
  });
});

describe("one layout from the first paint to the settled paint", () => {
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
    expect(settled.cards).toContain(t("pane.objectives"));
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

describe("one round read for every reader", () => {
  const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });

  it("gives a newer read of a round to every reader of it, not only the one that asked", async () => {
    let phase = "starting";
    vi.stubGlobal("fetch", vi.fn(async () => json({ round: 5102, phase })));
    let reloadFirst = () => undefined as void;
    function First() {
      const read = useResource("/api/rounds/{round_id}/", { params: { round_id: 5102 } });
      reloadFirst = read.reload;
      return <p data-testid="first">{read.data?.phase}</p>;
    }
    function Second() {
      const read = useResource("/api/rounds/{round_id}/", { params: { round_id: 5102 } });
      return <p data-testid="second">{read.data?.phase}</p>;
    }
    render(<><First /><Second /></>);
    await waitFor(() => expect(screen.getByTestId("second").textContent).toBe("starting"));
    phase = "running";
    reloadFirst();
    await waitFor(() => expect(screen.getByTestId("second").textContent).toBe("running"));
  });

  it("knows the end reason from the round.ending event, before the round has ended", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => (String(input).includes("/events/")
      ? json({ events: [{ seq: 1, kind: "round.ending", at: "2026-12-04T07:00:00Z", body: { reason: "forfeit_attack" } }], next: 1 })
      : json({}))));
    function Hears() {
      useEndReasonHeard(5103);
      return null;
    }
    render(<Hears />);
    await waitFor(() => expect(rememberedEndReason(5103)).toBe("forfeit_attack"));
  });
});

describe("a console whose range was returned", () => {
  it("says the range was returned once and drops the forfeit button and the panes", async () => {
    rememberRound({
      round: 5509, allocation: 1021, wargame: "board", problem: null, matchup: "pvp", phase: "running", ending: false, starting_since: null,
      players: [{ side: "attack", client: "human", username: "red", bot_name: "", step: "", bot_run: null, left_of_round_s: null }],
      started: "2026-01-01T00:00:00Z", ends_at: null, ended: null, end_reason: "", ended_by: "", ended_by_role: "", operated: true, judge_at: null,
    });
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/events/") || url.includes("/rounds/5509/")) return new Response(JSON.stringify({ errors: [{ path: "", code: "unknown_round" }] }), { status: 404, headers: { "Content-Type": "application/json" } });
      return json([]);
    }));
    const page = render(<RoundDefence params={{ round: "5509" }} />);
    expect(await screen.findByText(t("lobby.closed"))).toBeTruthy();
    expect(page.container.textContent).not.toContain(t("error.unknown_round"));
    expect(screen.queryByText(t("round.forfeit"))).toBeNull();
    expect(document.querySelector(".console-main, .aside")).toBeNull();
  });
});

describe("ended console objective cards", () => {
  it("shows detection and response once judged, both O and X", async () => {
    vi.stubGlobal("fetch", answer((url) => (url.includes("/score/")
      ? { pending: false, objectives: { lost: [{ key: "a", name: "Objective A", difficulty: 1, detected: true, responded: false, response_seconds: null, attributed_marker: null, penalty: false }], kept: [], weighted: 1 }, free_actions: { by_origin: [] } }
      : { phase: "ended", objectives: [{ key: "a", name: "Objective A", state: "lost", seen: true }] })));
    render(<Objectives round={51} side="defence" placement="main" />);
    await waitFor(() => expect(screen.getByText(t("objective.responded", { mark: t("mark.no") }))).toBeTruthy());
    expect(screen.getByText(t("objective.detected", { mark: t("mark.yes") }))).toBeTruthy();
  });

  it("shows no live detection mark after the end while the judge is pending", async () => {
    vi.stubGlobal("fetch", answer((url) => (url.includes("/score/")
      ? { pending: true, objectives: { lost: [], kept: [], weighted: 0 }, free_actions: { by_origin: [] } }
      : { phase: "ended", objectives: [{ key: "a", name: "Objective A", state: "lost", seen: true }] })));
    render(<Objectives round={52} side="defence" placement="main" />);
    await waitFor(() => expect(screen.getByText("Objective A")).toBeTruthy());
    expect(screen.queryByText(t("objective.detected", { mark: t("mark.yes") }))).toBeNull();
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
