import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { RoundAttack } from "../pages/RoundAttack";
import { RoundDefence } from "../pages/RoundDefence";
import { RoundLobby } from "../pages/RoundLobby";
import { Kibana } from "../panes/Kibana";
import { wargameName } from "../wargame";
import { t } from "../strings";
import { forgetServerClock } from "../api/serverClock";
import { forgetRounds, rememberedEndReason, rememberLootTaken, rememberMatchup, rememberRound, rememberRoundLine } from "../roundMemory";
import { useResource } from "../api/hooks";
import { useEndReasonHeard } from "./roundOver";
import { endFact, RoundHeader } from "./RoundHeader";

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

function memoTitle(): string | undefined {
  return document.querySelector(".memo-title")?.textContent ?? undefined;
}

const pvpState = (round: number) => ({
  round, matchup: "pvp", phase: "running", started: null, ends_at: null, end_reason: "",
  brief: { title: "First wargame", summary: "", body: "" }, target: { public_url: "https://w1.range.fsl.aps.or.kr/", hosts: ["w1.range.fsl.aps.or.kr"] },
  objectives: [{ key: "a", name: "Objective A", state: "kept", seen: null }], origins: [], remaining: { origin: null, left: 0, total: 0, spent: [] }, takes_loot: false,
});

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

const judgedScore = { pending: false, objectives: { lost: [{ key: "a", name: "Objective A", detected: true, penalty: false }], kept: [{ key: "b", name: "Objective B" }] }, free_actions: { by_origin: [] }, mistakes: [] };

const pendingScore = { ...judgedScore, pending: true };

type Answer = (url: string) => Response | Promise<Response> | undefined;

function serve(answer: Answer) {
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url.includes("/events/")) return json({ events: [], next: 0 });
    return (await answer(url)) ?? notFound();
  }));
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

function serveAfter(gate: Promise<void>, answer: (url: string) => Response) {
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    await gate;
    return answer(String(input));
  }));
}

function primeAsTheAppDoes(round: number, state: ConsoleState, seat: Seat) {
  const shown = roundOf(round, state, seat);
  const line = { round, phase: shown.phase as "starting" | "running" | "ended", matchup: "pvp", wargame: "w1", ending: shown.ending, players: shown.players as never };
  rememberRoundLine(seat === "opener" ? { ...line, allocation: 960, operated: true } : line);
  rememberLootTaken("w1", true);
}

interface Layout {
  header: string[];
  rail: string[];
  crumbs: string[];
}

function layoutNow(): Layout {
  const main = document.querySelector("main.app-main");
  const header = [...(main?.children ?? [])].filter((child) => !child.classList.contains("console")).map((child) => child.className);
  const rail = [...document.querySelectorAll(".rail-btn")].map((button) => button.textContent ?? "");
  const crumbs = [...document.querySelectorAll(".topnav-crumbs > *")].map((crumb) => crumb.textContent ?? "");
  return { header, rail, crumbs };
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

describe("the problem memo", () => {
  const botState = (round: number) => ({
    ...sideState(round), matchup: "def_vs_bot",
    brief: { title: "Site defence", summary: "Keep the site's members safe.", body: "First paragraph.\n\n## What you have\n\n- WAF terminal\n- Kibana" },
  });

  it("opens on the summary, grows into the body, shrinks back and closes to the button alone", async () => {
    serve((url) => {
      if (url === "/api/rounds/63/") return json(roundDetail(63, { matchup: "def_vs_bot", problem: 1 }));
      if (url.includes("/state/")) return json(botState(63));
      return undefined;
    });
    render(<RoundDefence params={{ round: "63" }} />);
    await waitFor(() => expect(memoTitle()).toBe("Site defence"));
    expect(document.querySelector(".memo-summary")?.textContent).toBe("Keep the site's members safe.");
    expect(document.querySelector(".memo-card")?.textContent).not.toContain("Objective A");
    expect(screen.getByRole("button", { name: t("memo.close") })).toBeTruthy();
    fireEvent.click(document.querySelector(".memo-card.is-summary")!);
    expect(document.querySelector(".memo-card.is-body h4")?.textContent).toBe("What you have");
    expect([...document.querySelectorAll(".memo-card.is-body li")].map((item) => item.textContent)).toEqual(["WAF terminal", "Kibana"]);
    fireEvent.click(screen.getByRole("button", { name: t("memo.shrink") }));
    expect(document.querySelector(".memo-card.is-summary")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: t("memo.close") }));
    expect(document.querySelector(".memo-card")).toBeNull();
    expect(screen.getByRole("button", { name: t("memo.open") }).getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(screen.getByRole("button", { name: t("memo.open") }));
    expect(memoTitle()).toBe("Site defence");
  });

  it("keeps the memo closed across a reload once the learner closed it", async () => {
    serve((url) => (url.includes("/state/") ? json(botState(64)) : url === "/api/rounds/64/" ? json(roundDetail(64, { matchup: "def_vs_bot", problem: 1 })) : undefined));
    const first = render(<RoundDefence params={{ round: "64" }} />);
    await waitFor(() => expect(memoTitle()).toBe("Site defence"));
    fireEvent.click(screen.getByRole("button", { name: t("memo.close") }));
    first.unmount();
    render(<RoundDefence params={{ round: "64" }} />);
    await settle();
    expect(document.querySelector(".memo-card")).toBeNull();
  });

  it("has no right-hand column on either console", async () => {
    serve((url) => (url.includes("/state/") ? json(pvpState(65)) : url === "/api/rounds/65/" ? json(roundDetail(65)) : undefined));
    render(<RoundAttack params={{ round: "65" }} />);
    await waitFor(() => expect(memoTitle()).toBe(wargameName("w1")));
    expect(document.querySelector("aside")).toBeNull();
    expect(document.body.textContent).not.toContain("Objective A");
  });
});

describe("ended console while the judge is pending (round 1007)", () => {
  it("shows an ended Kibana pane as a frame holding only the judge line", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      return json({ phase: "ended", objectives: [] });
    }));
    render(<Kibana round={73} side="defence" />);
    await new Promise((done) => setTimeout(done, 50));
    expect(document.querySelector(".frame-empty")?.textContent).toBe(t("score.pending"));
    expect(document.querySelector("iframe")).toBeNull();
  });
});

describe("the problem memo from the first paint", () => {
  it.each([["attack", RoundAttack], ["defence", RoundDefence]] as const)("puts the memo button on the %s console before any read answers", (_side, Page) => {
    rememberMatchup(104, "pvp");
    vi.stubGlobal("fetch", vi.fn(never));
    render(<Page params={{ round: "104" }} />);
    expect(screen.getByRole("button", { name: t("memo.open") })).toBeTruthy();
  });

  it("knows the matchup from the range page before the console opens, so the memo is titled from the first paint", async () => {
    serve((url) => {
      if (url.endsWith("/heartbeat/")) return json({ expires_at: "2026-01-01T00:30:00Z" });
      if (url === "/api/problems/" || url.startsWith("/api/bot-steps/") || url.startsWith("/api/accounts/")) return json([]);
      if (url === "/api/allocations/905/") return json({ allocation: 905, wargame: "w1", slot: 1, ready: true, objective_fallen: false, expires_at: "2026-01-01T00:30:00Z", closed: null, ended_rounds: 0,
        rounds: [{ ...roundDetail(105), problem_title: null }] });
      return undefined;
    });
    history.replaceState(null, "", "/allocations/905");
    render(<RoundLobby params={{ allocation: "905" }} />);
    await waitFor(() => expect(document.body.textContent).toContain("105"));
    cleanup();
    vi.stubGlobal("fetch", vi.fn(never));
    render(<RoundDefence params={{ round: "105" }} />);
    expect(memoTitle()).toBe(wargameName("w1"));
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
    render(<Kibana round={108} side="defence" />);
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
    expect(settled.rail).toEqual(first.rail);
    if (seat === "opener") expect(settled.crumbs).toEqual(first.crumbs);
    expect(settled.crumbs).toContain(t("allocation.name", { allocation: 960 }));
    expect(settled.header).toEqual(["roundbar"]);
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
      round: 5509, allocation: 1021, wargame: "w1", problem: null, matchup: "pvp", phase: "running", ending: false, starting_since: null,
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

describe("round header after the time runs out", () => {
  it("offers the result as soon as the time is up, before the round reads as ended", async () => {
    const past = new Date(Date.now() - 2_000).toISOString();
    vi.stubGlobal("fetch", answer(() => ({ round: 53, allocation: 1, wargame: "w1", problem: null, matchup: "pvp", phase: "running", ending: false, players: [], started: null, ends_at: past, ended: null, end_reason: null, operated: false })));
    render(<RoundHeader round={53} side="defence" />);
    await waitFor(() => expect(screen.getByText(t("round.see_result"))).toBeTruthy());
    expect(screen.queryByText(t("round.forfeit"))).toBeNull();
  });
});

describe("the round header of a round whose opponent Agent stopped", () => {
  it("says the opponent Agent stopped, in Korean and not as the code", () => {
    expect(endFact("bot_failed")).toEqual([{ label: "", value: t("end_reason.bot_failed") }]);
    expect(t("end_reason.bot_failed")).not.toContain("bot_failed");
  });
});
