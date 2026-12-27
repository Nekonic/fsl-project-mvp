import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/preact";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { RoundEvent } from "../api/follow";
import { RoundAttack } from "../pages/RoundAttack";
import { RoundDefence } from "../pages/RoundDefence";
import type { Side } from "../panes/types";
import { rememberRound, rememberRoundLine } from "../roundMemory";
import { t, tFor } from "../strings";
import { rememberWargames } from "../wargame";
import { FakeEventSource, sendToRound } from "../testing/fakeEventSource";
import { settled } from "../testing/page";
import { human, ROUND, secondsFromNow, serveRound } from "../testing/round";
import { json, refusal } from "../testing/serve";
import { SignedIn } from "../testing/signedIn";
import { readRoundAhead } from "./RoundHeader";

function openConsole(side: Side, username = side === "attack" ? "red-player" : "blue-player") {
  const Page = side === "attack" ? RoundAttack : RoundDefence;
  return render(<SignedIn user={username}><Page params={{ round: String(ROUND) }} /></SignedIn>);
}

async function bar(text: string): Promise<HTMLElement> {
  return waitFor(() => {
    const found = document.querySelector<HTMLElement>(".roundbar");
    expect(found?.textContent).toContain(text);
    return found!;
  });
}

beforeEach(() => {
  history.replaceState(null, "", "/");
});

describe("the console's header", () => {
  const chances = t("mistakes.left", { left: 3, allowed: 3 });

  it.each([
    ["attack", "blue-player", false],
    ["defence", "red-player", true],
  ] as const)("on the %s side names the opponent %s and the time left, and the remaining chances: %s", async (side, opponent, counted) => {
    vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"] });
    serveRound({ round: { ends_at: secondsFromNow(754.2) } });
    openConsole(side);
    const shown = await bar(opponent);
    expect(shown.textContent).toContain(`${t("round.time_left")}12:35`);
    act(() => { vi.advanceTimersByTime(1_000); });
    expect(shown.textContent).toContain(`${t("round.time_left")}12:34`);
    expect(shown.textContent?.includes(chances)).toBe(counted);
    expect([...document.querySelectorAll(".topnav, .topnav-crumbs, .topnav-links")]).toEqual([shown]);
    expect(within(shown).getAllByRole("link").map((link) => link.getAttribute("href"))).toEqual(["/"]);
  });

  it("names a bot opponent by its level only", async () => {
    const agent = { ...human("attack", null), client: "bot", bot_name: "claude-code", step: "2", bot_run: "running" };
    serveRound({ round: { matchup: "def_vs_bot", players: [agent, human("defence", "blue-player")] } });
    openConsole("defence");
    const name = t("lobby.player.step", { step: tFor("bot_step", "2") });
    expect((await bar(name)).querySelector(".roundbar-fact")?.textContent).toBe(`${t("round.opponent")}${name}`);
  });

  it.each([
    ["attack", 61, false],
    ["attack", 60, true],
    ["defence", 60, false],
  ] as const)("on the %s side with %i seconds left shows the time in red: %s", async (side, seconds, red) => {
    vi.useFakeTimers({ toFake: ["Date"] });
    serveRound({ round: { ends_at: secondsFromNow(seconds) } });
    openConsole(side);
    const shown = await bar(t("round.time_left"));
    expect(within(shown).getByText(seconds === 60 ? "01:00" : "01:01").closest("[data-tone='danger']") !== null).toBe(red);
  });

  it.each(["attack", "defence"] as const)("gives up the %s seat only on the second press, says at once that the round is ending, and moves to the result", async (side) => {
    let taken: () => void = () => undefined;
    const FORFEIT = `POST ${side}/forfeit/`;
    const served = serveRound({ answers: { [FORFEIT]: () => new Promise((done) => { taken = () => done(json({})); }) } });
    const forfeits = () => served.calls.map(({ call }) => call).filter((call) => call.endsWith("/forfeit/"));
    openConsole(side);
    fireEvent.click(await screen.findByRole("button", { name: t("round.forfeit") }));
    expect(forfeits()).toEqual([]);
    fireEvent.click(screen.getByRole("button", { name: t("round.forfeit_confirm") }));
    expect(within(await bar(t("phase.ending"))).queryByRole("button")).toBeNull();
    taken();
    await waitFor(() => expect(location.pathname).toBe(`/rounds/${ROUND}/result`));
    expect(forfeits()).toEqual([FORFEIT]);
  });

  it("says why giving up was refused", async () => {
    serveRound({ answers: { "POST defence/forfeit/": () => refusal(409, "round_closed") } });
    openConsole("defence");
    fireEvent.click(await screen.findByRole("button", { name: t("round.forfeit") }));
    fireEvent.click(screen.getByRole("button", { name: t("round.forfeit_confirm") }));
    expect(await screen.findByText(t("error.round_closed"))).toBeTruthy();
  });

  it("of a round that had ended before the console was opened says so, offers the result and no give up, and stays", async () => {
    serveRound({ round: { phase: "ended", end_reason: "forfeit_defence" } });
    openConsole("defence");
    const shown = await bar(t("end_reason.forfeit_defence"));
    expect(within(shown).getByRole("link", { name: t("round.see_result") }).getAttribute("href")).toBe(`/rounds/${ROUND}/result?side=defence`);
    expect(within(shown).queryByRole("button", { name: t("round.forfeit") })).toBeNull();
    await settled();
    expect(location.pathname).toBe("/");
  });

  it("moves to the result by itself when the time is up", async () => {
    vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"] });
    serveRound({ round: { ends_at: secondsFromNow(3) } });
    openConsole("attack");
    await bar(t("round.time_left"));
    act(() => { vi.advanceTimersByTime(2_000); });
    await settled();
    expect(location.pathname).toBe("/");
    act(() => { vi.advanceTimersByTime(2_000); });
    await waitFor(() => expect(`${location.pathname}${location.search}`).toBe(`/rounds/${ROUND}/result?side=attack`));
  });

  it("of a round that starts to end says so, and moves to the result as soon as the event tells the reason", async () => {
    const { round } = serveRound();
    openConsole("defence");
    await bar(t("round.time_left"));
    round.ending = true;
    sendToRound(ROUND, { id: 1, kind: "player.joined" });
    expect(within(await bar(t("phase.ending"))).queryByRole("button")).toBeNull();
    expect(location.pathname).toBe("/");
    sendToRound(ROUND, { id: 2, kind: "round.ending", body: { reason: "forfeit_attack" } });
    await waitFor(() => expect(`${location.pathname}${location.search}`).toBe(`/rounds/${ROUND}/result?side=defence`));
  });

  it.each([
    ["is being ended", { ending: true }],
    ["ran out of time", { ends_at: secondsFromNow(-1) }],
  ])("opened on a round that %s stays when the round has ended, and offers the result", async (_state, given) => {
    const { round } = serveRound({ round: given });
    openConsole("defence");
    await bar("red-player");
    Object.assign(round, { phase: "ended", ending: false, end_reason: "time_limit" });
    sendToRound(ROUND, { id: 1, kind: "round.ended", body: { reason: "time_limit" } });
    const shown = await bar(t("end_reason.time_limit"));
    expect(within(shown).getByRole("link", { name: t("round.see_result") })).toBeTruthy();
    await settled();
    expect(location.pathname).toBe("/");
  });

  it("shows the whole time at the start by the server's clock, however long the page was open and however wrong the browser's clock is", async () => {
    const AHEAD_MS = 40_000;
    vi.useFakeTimers({ toFake: ["Date"] });
    const served = serveRound({ round: { phase: "created", started: null, ends_at: null, operated: false } });
    served.answers["GET "] = () => {
      const answer = json(served.round);
      answer.headers.set("Date", new Date(Date.now() + AHEAD_MS).toUTCString());
      return answer;
    };
    openConsole("attack");
    expect(within(await bar("blue-player")).queryByRole("button")).toBeNull();
    vi.setSystemTime(Date.now() + 45_000);
    Object.assign(served.round, { phase: "running", started: secondsFromNow(40), ends_at: secondsFromNow(15 * 60 + 40) });
    sendToRound(ROUND, { id: 1, kind: "round.started" });
    expect((await bar(t("round.time_left"))).textContent).toMatch(/15:00|14:59/);
  });

  it.each([["running", true], ["created", false]])("says that every IP is blocked while the round is %s: %s", async (phase, said) => {
    serveRound({ round: { phase }, state: { remaining: { origin: null, left: 0, total: 0, spent: [] } } });
    openConsole("attack");
    expect((await bar("blue-player")).textContent?.includes(t("error.origins_spent"))).toBe(said);
  });

  it("shows the attacker the IP in use in red from the moment it is blocked until another one is worn", async () => {
    const [blocked, next] = ["5.188.10.10", "181.8.0.10"];
    const worn = (ip: string, spent: boolean) => ({ origin: { id: ip, label: "RU", ip }, left: 2, total: 3, spent: [], origin_spent: spent });
    const { state } = serveRound({ state: { remaining: worn(blocked, false) } });
    openConsole("attack");
    const red = () => [...document.querySelectorAll(".roundbar [data-tone='danger']")].map((fact) => fact.textContent);
    await bar("blue-player");
    expect(red()).toEqual([]);
    state.remaining = worn(blocked, true);
    sendToRound(ROUND, { id: 1, kind: "origin.spent" });
    await waitFor(() => expect(red()).toEqual([`${blocked}${t("origins.current_spent")}`]));
    state.remaining = worn(next, false);
    sendToRound(ROUND, { id: 2, kind: "origin.switched" });
    await waitFor(() => expect(red()).toEqual([]));
  });

  it("counts a mistake down as soon as it is told, shows the last chance in red, and starts the next round with every chance", async () => {
    const left = (count: number) => t("mistakes.left", { left: count, allowed: 3 });
    const { state } = serveRound({
      answers: {
        "GET /api/rounds/96/": () => json({ round: 96, matchup: "pvp", phase: "running", players: [] }),
        "GET /api/rounds/96/defence/state/": () => json({ phase: "running", objectives: [], mistakes: state.mistakes }),
      },
    });
    const page = openConsole("defence");
    await bar(left(3));
    sendToRound(ROUND, { id: 7, kind: "defence.mistake", body: { mistake: "customer_denied", engine: "waf", version: 2, count: 1, left: 2 } });
    const red = () => [...document.querySelectorAll(".roundbar [data-tone='danger']")].map((fact) => fact.textContent);
    await bar(left(2));
    expect(red()).toEqual([]);
    sendToRound(ROUND, { id: 8, kind: "defence.mistake", body: { mistake: "customer_denied", engine: "waf", version: 3, count: 2, left: 1 } });
    await bar(left(1));
    expect(red()).toEqual([left(1)]);
    page.rerender(<SignedIn user="blue-player"><RoundDefence params={{ round: "96" }} /></SignedIn>);
    await bar(left(3));
  });

  it("of a round another player is starting counts the seconds since the start, and from the new start after a refused one", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    const { round } = serveRound({ round: { phase: "starting", starting_since: secondsFromNow(-12), started: null, ends_at: null, operated: false } });
    openConsole("defence");
    await bar(t("lobby.starting_elapsed", { seconds: 12 }));
    Object.assign(round, { phase: "created", starting_since: null });
    sendToRound(ROUND, { id: 1, kind: "round.start_refused" });
    await waitFor(() => expect(document.querySelector(".roundbar")?.textContent).not.toContain(t("lobby.starting_elapsed", { seconds: 12 })));
    Object.assign(round, { phase: "starting", starting_since: secondsFromNow(-2) });
    sendToRound(ROUND, { id: 2, kind: "round.starting" });
    await bar(t("lobby.starting_elapsed", { seconds: 2 }));
  });

  const sandboxPlayers = [human("attack", "blue-player"), human("defence", "blue-player")];

  it.each<[string, Side, number, Record<string, unknown>, boolean | null]>([
    ["the defender of a 1:1 round", "defence", 1, { problem: null }, null],
    ["the defender of a problem that leaves the engine mode alone", "defence", 1, { problem: 3 }, false],
    ["the defender of a problem that sets it", "defence", 0, { problem: 3 }, true],
    ["the defender of a problem they cannot read", "defence", 0, { problem: 3 }, null],
    ["the player of a sandbox round opened on the attack", "attack", 1, { problem: null, matchup: "sandbox", players: sandboxPlayers }, null],
    ["the attacker", "attack", 0, { problem: null }, null],
  ])("tells %s in the %s console the engine mode the WAF starts in %i time(s), on landing and beside every pane, until the round runs", async (_who, side, times, round, sets) => {
    const problem = () => (sets === null ? refusal(404, "unknown_problem") : json({ id: 3, sets_rule_engine: sets }));
    const served = serveRound({ round: { phase: "created", started: null, ends_at: null, operated: false, ...round }, answers: { "GET /api/problems/3/": problem } });
    openConsole(side, "blue-player");
    const lines = () => screen.queryAllByText(t("lobby.engine_rule"));
    const told = async (count: number) => {
      await settled();
      expect(lines()).toHaveLength(count);
      expect(lines().filter((line) => line.closest("[inert]"))).toEqual([]);
    };
    await bar(round.matchup === "sandbox" ? chances : side === "attack" ? "blue-player" : "red-player");
    await told(times);
    for (const tab of screen.getAllByRole("tab")) {
      fireEvent.click(tab);
      await told(times);
    }
    Object.assign(served.round, { phase: "starting", starting_since: secondsFromNow(-1) });
    sendToRound(ROUND, { id: 1, kind: "round.starting" });
    await bar(t("lobby.starting_elapsed", { seconds: 1 }));
    await told(times);
    Object.assign(served.round, { phase: "running", ends_at: secondsFromNow(600) });
    sendToRound(ROUND, { id: 2, kind: "round.started" });
    await bar(t("round.time_left"));
    await told(0);
  });

  it("of a round that has not started is painted once, when its problem has said whether it sets the engine mode", async () => {
    let answer: () => void = () => undefined;
    serveRound({ round: { phase: "created", started: null, ends_at: null, problem: 3 }, answers: { "GET /api/problems/3/": () => new Promise((resolve) => { answer = () => resolve(json({ id: 3, sets_rule_engine: false })); }) } });
    openConsole("defence");
    await bar("");
    await settled();
    expect(document.querySelector(".roundbar-meta")?.textContent).toBe("");
    answer();
    const shown = await bar(t("lobby.engine_rule"));
    expect(shown.textContent).toContain("red-player");
    expect(shown.textContent).toContain(chances);
    expect(within(shown).getByRole("button", { name: t("lobby.start") })).toBeTruthy();
  });

  it("of a range that was returned says only that, with no chances, no error and no pane", async () => {
    const gone = () => refusal(404, "unknown_round");
    const served = serveRound({ answers: { "GET ": gone, "GET events/": gone } });
    rememberRound(served.round as never);
    openConsole("defence");
    const shown = await bar(t("lobby.closed"));
    expect(shown.textContent).not.toContain(chances);
    expect(within(shown).queryByRole("button")).toBeNull();
    expect(screen.queryByText(t("error.unknown_round"))).toBeNull();
    expect(document.querySelector(".rail-btn")).toBeNull();
  });

  it("that its opener deletes before the start says so to the player who waits in it, with no pane", async () => {
    const served = serveRound({ round: { phase: "created", started: null, ends_at: null } });
    openConsole("defence");
    await bar("red-player");
    await waitFor(() => expect(document.querySelector(".rail-btn")).toBeTruthy());
    const gone = () => refusal(404, "unknown_round");
    Object.assign(served.answers, { "GET ": gone, "GET events/": gone, "GET defence/state/": gone });
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    FakeEventSource.live(ROUND)!.fail();
    await act(async () => { await vi.advanceTimersByTimeAsync(3_100); });
    vi.useRealTimers();
    await bar(t("lobby.discarded"));
    expect(screen.getByRole("link", { name: t("common.to_home") }).getAttribute("href")).toBe("/");
    await waitFor(() => expect(document.querySelector(".rail-btn")).toBeNull());
  });

  it("whose rows are gone leads to its record", async () => {
    const gone = () => refusal(404, "unknown_round");
    serveRound({ answers: { "GET ": gone, "GET events/": gone, "GET /api/records/": () => json([{ record: 84 }]) } });
    openConsole("defence");
    await vi.waitFor(() => expect(location.pathname).toBe("/records/84"));
  });
});

describe("a round started from its console", () => {
  const START = "POST start/";
  const startButton = () => screen.queryByRole("button", { name: t("lobby.start") });
  const starting = (seconds: number) => bar(t("lobby.starting_elapsed", { seconds }));
  const pass = (ms: number) => act(() => { vi.advanceTimersByTime(ms); });

  async function pressed() {
    vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"] });
    let answer: (response: Response) => void = () => undefined;
    const served = serveRound({ round: { phase: "created", started: null, ends_at: null }, answers: { [START]: () => new Promise((resolve) => { answer = resolve; }) } });
    openConsole("defence");
    await waitFor(() => expect(startButton()).toBeTruthy());
    fireEvent.click(startButton()!);
    await waitFor(() => expect(served.calls.map(({ call }) => call)).toContain(START));
    pass(5_100);
    await starting(5);
    expect(startButton()).toBeNull();
    return { ...served, answer: (response: Response) => answer(response) };
  }

  it("counts the seconds from the press, also when the server then names a later start", async () => {
    const { round, calls, answer } = await pressed();
    Object.assign(round, { phase: "starting", starting_since: secondsFromNow(-1) });
    calls.length = 0;
    answer(json({ round: ROUND, phase: "starting" }));
    await waitFor(() => expect(calls.map(({ call }) => call)).toContain("GET "));
    await settled();
    await starting(5);
    pass(1_000);
    await starting(6);
  });

  it("says why the start was refused, and counts from 0 again on the next press", async () => {
    const { answer } = await pressed();
    answer(refusal(503, "range_unavailable"));
    expect(await screen.findByText(t("error.range_unavailable"))).toBeTruthy();
    fireEvent.click(startButton()!);
    await starting(0);
  });
});

it.each([["running", 1], ["ended", 0]])("a console of a round that is %s holds its range with %i heartbeat", async (phase, beats) => {
  const { calls } = serveRound({ round: { phase, end_reason: phase === "ended" ? "time_limit" : "" } });
  openConsole("defence");
  await bar("red-player");
  expect(calls.filter(({ call }) => call === "POST /api/allocations/970/heartbeat/")).toHaveLength(beats);
});

describe("the console's layout", () => {
  const running = { started: "2026-01-01T00:00:00Z", ends_at: secondsFromNow(600) };
  const STEPS: Array<[string, Record<string, unknown>, RoundEvent["kind"][]]> = [
    ["running", { ...running, phase: "running" }, ["round.started", "rule.applied"]],
    ["last minute", { ends_at: secondsFromNow(30) }, ["objective.lost", "player.joined"]],
    ["ending", { ending: true }, ["round.ending"]],
  ];

  function layout() {
    const main = document.querySelector("main.app-main");
    return {
      above: [...document.querySelectorAll(".app > *, .app-main > *")].filter((child) => child !== main).map((child) => child.className),
      memo: document.querySelector(".memo") !== null,
      rail: [...document.querySelectorAll(".rail-btn")].map((button) => button.textContent),
      open: document.querySelector(".rail-btn[aria-selected='true']")?.textContent,
    };
  }

  it.each([["attack", true], ["defence", false]] as const)("of the %s side stays as first painted from the wait to the end, for the one who opened the range: %s", async (side, operated) => {
    const served = serveRound({ round: { phase: "created", started: null, ends_at: null, operated }, state: { ids: { version: 0 }, waf: { version: 0 } } });
    const { players } = served.round;
    rememberRoundLine({ round: ROUND, phase: "created", matchup: "pvp", wargame: "w1", ending: false, players: players as never, ...(operated ? { allocation: 970, operated } : {}) });
    await readRoundAhead(ROUND, true, side);
    openConsole(side);
    const first = layout();
    expect(first).toEqual({
      above: ["topnav roundbar", "console"],
      memo: true,
      rail: (side === "attack" ? ["pane.terminal_kali", "pane.site", "pane.origins", "pane.loot"] as const : ["pane.kibana", "pane.map", "pane.terminal_waf", "pane.terminal_ids"] as const).map((key) => t(key)),
      open: t(side === "attack" ? "pane.terminal_kali" : "pane.kibana"),
    });
    let event = 0;
    for (const [step, round, kinds] of STEPS) {
      Object.assign(served.round, round);
      await act(async () => sendToRound(ROUND, ...kinds.map((kind) => ({ id: event += 1, kind }))));
      await settled();
      expect({ step, ...layout() }).toEqual({ step, ...first });
    }
  });
});

it("a console of a wargame that takes no loot has no loot box", async () => {
  serveRound({ state: { takes_loot: false } });
  openConsole("attack");
  await bar("blue-player");
  expect(screen.getAllByRole("tab").map((tab) => tab.textContent)).toEqual([t("pane.terminal_kali"), t("pane.site"), t("pane.origins")]);
});

it("opens the WAF and the IDS shell from the left menu, and keeps every opened pane's frame with no keyboard while another is shown", async () => {
  const shell = (box: string) => () => json({ ws_url: `about:blank#${box}`, ssh: null });
  const served = serveRound({ answers: { "GET defence/kibana/": () => json({ space_url: "about:blank#kibana" }), "GET defence/waf/terminal/": shell("waf"), "GET defence/ids/terminal/": shell("ids") } });
  openConsole("defence");
  const open = (label: string) => fireEvent.click(screen.getByRole("tab", { name: label }));
  const kibana = await screen.findByTitle(t("pane.kibana"));
  open(t("pane.terminal_waf"));
  const waf = await screen.findByTitle(t("terminal.waf.title"));
  open(t("pane.terminal_ids"));
  const ids = await screen.findByTitle(t("terminal.ids.title"));
  const frames = [kibana, waf, ids];
  const shown = () => frames.filter((frame) => frame.isConnected && !frame.closest("[inert], [hidden]")).map((frame) => frame.getAttribute("src"));
  expect(shown()).toEqual(["about:blank#ids"]);
  open(t("pane.terminal_waf"));
  expect(shown()).toEqual(["about:blank#waf"]);
  expect(frames.every((frame) => frame.isConnected)).toBe(true);
  expect(document.querySelector(".pane-bar")).toBeNull();
  expect(served.calls.filter(({ call }) => call.endsWith("/terminal/"))).toHaveLength(2);
});

describe("the problem memo", () => {
  const card = () => document.querySelector(".memo-card");
  const press = (key: "memo.open" | "memo.grow" | "memo.shrink" | "memo.close") => fireEvent.click(screen.getByRole("button", { name: t(key) }));

  it("opens on the summary, grows into the body, shrinks back, closes to its button and stays closed after a reload", async () => {
    serveRound({ round: { matchup: "def_vs_bot", problem: 1 } });
    openConsole("defence");
    await waitFor(() => expect(card()?.textContent).toContain("Problem summary"));
    expect(card()?.textContent).not.toContain("Problem body");
    press("memo.grow");
    expect(card()?.textContent).toContain("Problem body");
    press("memo.shrink");
    expect(card()?.textContent).not.toContain("Problem body");
    press("memo.close");
    expect(card()).toBeNull();
    expect(screen.getByRole("button", { name: t("memo.open") }).getAttribute("aria-expanded")).toBe("false");
    cleanup();
    openConsole("defence");
    await bar("red-player");
    expect(card()).toBeNull();
    press("memo.open");
    expect(card()?.textContent).toContain("Problem summary");
  });

  it("is about the wargame in a 1:1 round, which has no problem, and names the target's address", async () => {
    rememberWargames([{ id: "w1", name: "First wargame" }]);
    serveRound();
    openConsole("attack");
    await waitFor(() => expect(card()?.textContent).toContain("https://w1.range.fsl.aps.or.kr/"));
    expect(document.querySelector(".memo-title")?.textContent).toBe("w1 First wargame");
    expect(card()?.textContent).not.toContain("Problem");
  });
});

describe("the attacker's missions", () => {
  const STEP_LINES = [
    { key: "visit", name: "Visit the site", group: "step", done: true },
    { key: "scan", name: "Scan the ports", group: "step", done: false },
  ];
  const OBJECTIVE_LINES = [
    { key: "partial", name: "Some accounts", group: "objective", done: true },
    { key: "admin", name: "The admin account", group: "objective", done: false },
  ];
  const heads = () => [...document.querySelectorAll(".missions-head")].map((head) => head.textContent);
  const rows = () => [...document.querySelectorAll(".mission")].map((row) => row.textContent);

  it("number the steps to do, mark a fallen objective, and leave their count beside the closed memo", async () => {
    serveRound({ round: { matchup: "sandbox", players: [human("attack", "learner"), human("defence", "learner")] }, state: { missions: [...STEP_LINES, ...OBJECTIVE_LINES] } });
    openConsole("attack", "learner");
    await waitFor(() => expect(heads()).toEqual([t("missions.steps"), t("missions.objectives")]));
    expect(rows()).toEqual(["Visit the site", "2Scan the ports", `Some accounts${t("objective.lost")}`, "The admin account"]);
    fireEvent.click(screen.getByRole("button", { name: t("memo.close") }));
    expect(document.querySelector(".memo-count")?.textContent).toBe(t("missions.count", { done: 2, total: 4 }));
  });

  it("are never on the defender's memo", async () => {
    serveRound({ round: { problem: 7, matchup: "def_vs_bot" }, state: { missions: OBJECTIVE_LINES } });
    openConsole("defence");
    await waitFor(() => expect(document.querySelector(".memo-card")?.textContent).toContain("Problem summary"));
    expect(document.body.textContent).not.toContain("The admin account");
  });
});

describe("the sandbox console", () => {
  const opened = () => document.querySelector(".rail-btn[aria-selected='true']")?.textContent;

  it.each([["attack", "pane.terminal_kali"], ["defence", "pane.kibana"]] as const)("from the %s route waits for the matchup, then opens %s beside the tools of both teams", async (side, pane) => {
    let answer: () => void = () => undefined;
    const served = serveRound({ round: { matchup: "sandbox", players: [human("attack", "learner"), human("defence", "learner")] } });
    served.round.ends_at = secondsFromNow(59);
    served.answers["GET "] = () => new Promise((done) => { answer = () => done(json(served.round)); });
    openConsole(side, "learner");
    await waitFor(() => expect(screen.getByText(t("common.loading"))).toBeTruthy());
    expect(document.querySelector(".console")).toBeNull();
    answer();
    await waitFor(() => expect(opened()).toBe(t(pane)));
    const shown = await bar(t("round.time_left"));
    expect(shown.textContent).not.toContain(t("round.opponent"));
    expect(shown.textContent).toContain(t("mistakes.left", { left: 3, allowed: 3 }));
    expect(shown.querySelector("[data-tone='danger']")?.textContent).toContain("00:5");
    expect([...document.querySelectorAll(".rail > *")].map((item) => item.textContent).filter(Boolean)).toEqual([
      t("side.defence.team"), t("pane.kibana"), t("pane.map"), t("pane.terminal_waf"), t("pane.terminal_ids"),
      t("side.attack.team"), t("pane.terminal_kali"), t("pane.site"), t("pane.origins"), t("pane.loot"),
    ]);
  });

  it("shows the missions in the memo only beside a red tool", async () => {
    serveRound({ round: { matchup: "sandbox" }, state: { missions: [{ key: "scan", name: "Scan the ports", group: "step", done: false }] } });
    openConsole("defence", "learner");
    await waitFor(() => expect(document.querySelector(".memo-card")).toBeTruthy());
    expect(screen.queryByText("Scan the ports")).toBeNull();
    fireEvent.click(screen.getByRole("tab", { name: t("pane.terminal_kali") }));
    expect(await screen.findByText("Scan the ports")).toBeTruthy();
  });

  it("keeps the memo closed when the other side's tool is opened", async () => {
    serveRound({ round: { matchup: "sandbox" } });
    openConsole("defence", "learner");
    await waitFor(() => expect(document.querySelector(".memo-card")).toBeTruthy());
    fireEvent.click(screen.getByRole("button", { name: t("memo.close") }));
    fireEvent.click(screen.getByRole("tab", { name: t("pane.terminal_kali") }));
    await settled();
    expect(document.querySelector(".memo-card")).toBeNull();
  });
});

describe("a round that waits to be started", () => {
  it.each([
    ["the player who can start it", true, "blue-player", null, true],
    ["the player who waits for the one who opened the range", false, "blue-player", "red-player", false],
    ["a player whose opponent has not joined", false, null, null, false],
  ])("shows 시작 or whose start it waits for: %s", async (_who, operated, defender, awaited, starts) => {
    serveRound({ round: { phase: "created", started: null, ends_at: null, operated, players: [human("attack", "red-player"), human("defence", defender)] } });
    openConsole("attack", "red-player");
    await bar(t("round.opponent"));
    await settled();
    expect(screen.queryByText(t("round.awaiting_start", { name: "red-player" }))?.textContent ?? null).toBe(awaited && t("round.awaiting_start", { name: awaited }));
    expect(Boolean(screen.queryByRole("button", { name: t("lobby.start") }))).toBe(starts);
  });
});
