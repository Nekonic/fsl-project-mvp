import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/preact";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { SessionContext } from "../api/hooks";
import type { RoundEvent } from "../api/follow";
import { RoundAttack } from "../pages/RoundAttack";
import { RoundDefence } from "../pages/RoundDefence";
import type { Side } from "../panes/types";
import { rememberRound, rememberRoundLine } from "../roundMemory";
import { t, tFor } from "../strings";
import { sendToRound } from "../testing/fakeEventSource";
import { rememberWargames } from "../wargame";
import { human, ROUND, secondsFromNow, serveRound } from "../testing/round";
import { json, refusal } from "../testing/serve";
import { readRoundAhead } from "./RoundHeader";

function openConsole(side: Side, username = side === "attack" ? "red-player" : "blue-player") {
  const Page = side === "attack" ? RoundAttack : RoundDefence;
  const me = { user: username, approved: true, is_staff: false, must_change_password: false };
  return render(
    <SessionContext.Provider value={{ me, loading: false, reload: () => undefined, signedIn: () => undefined }}>
      <Page params={{ round: String(ROUND) }} />
    </SessionContext.Provider>,
  );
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
    vi.useFakeTimers({ toFake: ["Date"] });
    serveRound({ round: { ends_at: secondsFromNow(754.2) } });
    openConsole(side);
    const shown = await bar(opponent);
    expect(shown.textContent).toContain(`${t("round.time_left")}12:35`);
    expect(shown.textContent?.includes(chances)).toBe(counted);
    expect(within(shown).queryByRole("link")).toBeNull();
  });

  it("names a bot opponent by its level", async () => {
    serveRound({ round: { matchup: "def_vs_bot", players: [{ ...human("attack", ""), client: "bot", username: null, bot_name: "claude-code", step: "2" }, human("defence", "blue-player")] } });
    openConsole("defence");
    await bar(t("round.player_bot", { name: tFor("bot_step", "2") }));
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

  it.each([
    ["the one player of both seats", "blue-player", "red-player", false],
    ["the one player of both seats", "blue-player", "blue-player", true],
  ])("offers the attack console to %s (defence %s, attack %s): %s", async (_who, defender, attacker, offered) => {
    serveRound({ round: { players: [human("attack", attacker), human("defence", defender)] } });
    openConsole("defence", defender);
    const shown = await bar(t("round.time_left"));
    expect(within(shown).queryByRole("link", { name: t("page.attack") })?.getAttribute("href")).toBe(offered ? `/rounds/${ROUND}/attack` : undefined);
  });

  it.each(["attack", "defence"] as const)("gives up the %s seat and moves to the result only after the second press", async (side) => {
    const served = serveRound({ answers: { [`POST ${side}/forfeit/`]: () => json({}) } });
    const forfeits = () => served.calls.map(({ call }) => call).filter((call) => call.endsWith("/forfeit/"));
    openConsole(side);
    fireEvent.click(await screen.findByRole("button", { name: t("round.forfeit") }));
    expect(forfeits()).toEqual([]);
    fireEvent.click(screen.getByRole("button", { name: t("round.forfeit_confirm") }));
    await waitFor(() => expect(location.pathname).toBe(`/rounds/${ROUND}/result`));
    expect(forfeits()).toEqual([`POST ${side}/forfeit/`]);
  });

  it.each([
    ["whose time is up by the clock", { ends_at: "2026-01-01T00:20:00Z" }, "end_reason.time_limit", true],
    ["that is ending for a reason not yet told", { ending: true }, "phase.ending", false],
    ["that ended", { phase: "ended", end_reason: "forfeit_defence" }, "end_reason.forfeit_defence", true],
  ] as const)("of a round %s says so, offers the result once the reason is known and no give up", async (_case, round, said, result) => {
    serveRound({ round });
    openConsole("defence");
    const shown = await bar(t(said));
    expect(within(shown).queryByRole("link", { name: t("round.see_result") }) !== null).toBe(result);
    expect(within(shown).queryByRole("button", { name: t("round.forfeit") })).toBeNull();
  });

  it("of a round another player is starting counts the seconds since the start", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    serveRound({ round: { phase: "starting", starting_since: secondsFromNow(-12), started: null, ends_at: null } });
    openConsole("defence");
    await bar(t("lobby.starting_elapsed", { seconds: 12 }));
  });

  it("of a range that was returned says only that, with no error and no pane", async () => {
    const gone = () => refusal(404, "unknown_round");
    const served = serveRound({ answers: { "GET ": gone, "GET defence/state/": gone, "GET events/": gone } });
    rememberRound(served.round as never);
    openConsole("defence");
    const shown = await bar(t("lobby.closed"));
    expect(within(shown).queryByRole("button")).toBeNull();
    expect(screen.queryByText(t("error.unknown_round"))).toBeNull();
    expect(document.querySelector(".rail-btn")).toBeNull();
  });
});

describe("the console's layout", () => {
  const range = t("allocation.name", { allocation: 970 });
  const running = { started: "2026-01-01T00:00:00Z", ends_at: secondsFromNow(600) };
  const over = { phase: "ended", ended: "2026-01-01T00:10:00Z", end_reason: "time_limit", judge_at: secondsFromNow(600) };
  const STEPS: Array<[string, Record<string, unknown>, RoundEvent["kind"][]]> = [
    ["running", { ...running, phase: "running" }, ["round.started", "rule.applied"]],
    ["last minute", { ends_at: secondsFromNow(30) }, ["objective.lost", "player.joined"]],
    ["ending", { ending: true }, ["round.ending"]],
    ["ended", { ...over, ending: false }, ["round.ended"]],
    ["judged", {}, ["round.judged"]],
  ];

  function layout() {
    const main = document.querySelector("main.app-main");
    return {
      above: [...(main?.children ?? [])].filter((child) => !child.classList.contains("console")).map((child) => child.className),
      rail: [...document.querySelectorAll(".rail-btn")].map((button) => button.textContent),
      open: document.querySelector(".rail-btn[aria-selected='true']")?.textContent,
      crumbs: [...document.querySelectorAll(".topnav-crumbs > :not([aria-hidden])")].map((crumb) => crumb.textContent),
    };
  }

  async function settled() {
    await act(() => new Promise<void>((done) => setTimeout(done, 40)));
  }

  it.each([["attack", true], ["defence", false]] as const)("of the %s side stays as first painted from the wait to the judged result, for the one who opened the range: %s", async (side, operated) => {
    const served = serveRound({ round: { phase: "created", started: null, ends_at: null, operated }, state: { ids: { version: 0 }, waf: { version: 0 } } });
    const { players } = served.round;
    rememberRoundLine({ round: ROUND, phase: "created", matchup: "pvp", wargame: "w1", ending: false, players: players as never, ...(operated ? { allocation: 970, operated } : {}) });
    await readRoundAhead(ROUND, true, side);
    openConsole(side);
    const first = layout();
    expect(first).toEqual({
      above: ["roundbar"],
      rail: (side === "attack" ? ["pane.terminal_kali", "pane.site", "pane.origins", "pane.loot"] as const : ["pane.kibana", "pane.map", "pane.terminal_defence"] as const).map((key) => t(key)),
      open: t(side === "attack" ? "pane.terminal_kali" : "pane.kibana"),
      crumbs: expect.arrayContaining([range]),
    });
    expect([...document.querySelectorAll(".topnav-crumbs a")].some((link) => link.textContent === range)).toBe(operated);
    let event = 0;
    for (const [step, round, kinds] of STEPS) {
      Object.assign(served.round, round);
      await act(async () => sendToRound(ROUND, ...kinds.map((kind) => ({ id: event += 1, kind }))));
      await settled();
      expect({ step, ...layout() }).toEqual({ step, ...first });
    }
  });
});

it("keeps an opened pane's frame while another pane is shown, so coming back loads nothing again", async () => {
  serveRound({ answers: { "GET defence/kibana/": () => json({ space_url: "about:blank#kibana" }) } });
  openConsole("defence");
  const kibana = await screen.findByTitle(t("pane.kibana"));
  fireEvent.click(screen.getByRole("tab", { name: t("pane.terminal_defence") }));
  expect(screen.getByText(t("terminal.waf.title"))).toBeTruthy();
  expect(kibana.isConnected).toBe(true);
  expect(kibana.closest("[hidden]")).toBeNull();
  expect(kibana.closest("[inert]")).toBeTruthy();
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
    serveRound({ round: { matchup: "def_vs_bot" }, state: { missions: OBJECTIVE_LINES } });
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
    served.answers["GET "] = () => new Promise((done) => { answer = () => done(json(served.round)); });
    openConsole(side, "learner");
    await waitFor(() => expect(screen.getByText(t("common.loading"))).toBeTruthy());
    expect(document.querySelector(".console")).toBeNull();
    answer();
    await waitFor(() => expect(opened()).toBe(t(pane)));
    expect([...document.querySelectorAll(".rail > *")].map((item) => item.textContent).filter(Boolean)).toEqual([
      t("side.defence.team"), t("pane.kibana"), t("pane.map"), t("pane.terminal_defence"),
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
});
