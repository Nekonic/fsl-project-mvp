import { act, fireEvent, render, screen } from "@testing-library/preact";
import { describe, expect, it, vi } from "vitest";
import { ShellFrame } from "../panes/Terminal";
import { t } from "../strings";
import { sendToRound } from "../testing/fakeEventSource";
import { RoundAttack } from "./RoundAttack";
import { RoundDefence } from "./RoundDefence";

type Answers = Record<string, () => Response | Promise<Response>>;

const ROUND = 95;
const SERVER_AHEAD_MS = 40_000;

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json", Date: new Date(Date.now() + SERVER_AHEAD_MS).toUTCString() } });
}

const fromNow = (ms: number) => new Date(Date.now() + SERVER_AHEAD_MS + ms).toISOString();
const human = (side: string, username: string) => ({ side, client: "human", username, bot_name: "", step: "", bot_run: null, left_of_round_s: null });

function openConsole(side: "attack" | "defence", round: object = {}, state: object = {}, answers: Answers = {}) {
  document.cookie = "cr_csrf=token";
  const calls: string[] = [];
  const shown = {
    round: ROUND, allocation: 9, wargame: "w1", problem: null, matchup: "pvp", phase: "running", ending: false, players: [human("attack", "red-one"), human("defence", "blue-one")],
    started: null as string | null, starting_since: null as string | null, ends_at: null as string | null, ended: null, end_reason: "", ended_by: "", ended_by_role: "", operated: true, judge_at: null, ...round,
  };
  const sideState = () => ({
    round: ROUND, matchup: "pvp", phase: shown.phase, brief: { title: "", summary: "", body: "" }, target: { public_url: "https://w1.example/", hosts: ["w1.example"] },
    objectives: [], origins: [], remaining: { origin: null, left: 3, total: 5, spent: [] }, takes_loot: true, mistakes: { counted: true, allowed: 3, left: 3, made: [] }, ...state,
  });
  const given: Answers = {
    [`GET /api/rounds/${ROUND}/`]: () => json(200, shown),
    [`GET /api/rounds/${ROUND}/${side}/state/`]: () => json(200, sideState()),
    ...answers,
  };
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const call = `${init?.method ?? "GET"} ${String(input).split("?")[0]}`;
    calls.push(call);
    return given[call]?.() ?? json(404, { errors: [{ path: "", code: "not_found" }] });
  }));
  const Page = side === "attack" ? RoundAttack : RoundDefence;
  const page = render(<Page params={{ round: String(ROUND) }} />);
  return { calls, shown, page };
}

const bar = () => document.querySelector(".roundbar")?.textContent ?? "";
const button = (label: string) => screen.queryByRole("button", { name: label });
const barButtons = () => [...document.querySelectorAll(".roundbar-actions button")].map((one) => one.textContent);

describe("a round's console", () => {
  it.each([["running", ["POST /api/allocations/9/heartbeat/"]], ["ended", []]])("holds the range of a round that is %s with these calls: %j", async (phase, beats) => {
    const { calls } = openConsole("defence", { phase, end_reason: phase === "ended" ? "time_limit" : "" });
    await vi.waitFor(() => expect(bar()).toContain("red-one"));
    expect(calls.filter((call) => call.includes("/heartbeat/"))).toEqual(beats);
  });

  it("shows the round's whole time at its start and counts it by the server's clock, though it was opened long before", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    const { shown } = openConsole("attack", { phase: "created", operated: false });
    await vi.waitFor(() => expect(bar()).toContain("blue-one"));
    expect(barButtons()).toEqual([]);
    vi.setSystemTime(Date.now() + 45_000);
    Object.assign(shown, { phase: "running", started: fromNow(0), ends_at: fromNow(15 * 60_000) });
    sendToRound(ROUND, { id: 1, kind: "round.started" });
    await vi.waitFor(() => expect(bar()).toMatch(new RegExp(`${t("round.time_left")}(15:00|14:59)`)));
    expect(barButtons()).toEqual([t("round.forfeit")]);
  });

  it("shows the round ending as soon as the forfeit is confirmed, before the server answers", async () => {
    openConsole("attack", {}, {}, { [`POST /api/rounds/${ROUND}/attack/forfeit/`]: () => new Promise(() => undefined) });
    fireEvent.click(await screen.findByRole("button", { name: t("round.forfeit") }));
    fireEvent.click(screen.getByRole("button", { name: t("round.forfeit_confirm") }));
    await vi.waitFor(() => expect(bar()).toContain(t("phase.ending")));
    expect(barButtons()).toEqual([]);
  });

  it.each([["running", true], ["created", false]])("says that every IP is blocked while the round is %s: %s", async (phase, said) => {
    openConsole("attack", { phase }, { remaining: { origin: null, left: 0, total: 0, spent: [] } });
    await vi.waitFor(() => expect(bar()).toContain("blue-one"));
    expect(bar().includes(t("error.origins_spent"))).toBe(said);
  });

  it("has no loot box where the wargame takes no loot", async () => {
    openConsole("attack", {}, { takes_loot: false });
    await vi.waitFor(() => expect(bar()).toContain("blue-one"));
    expect(screen.getAllByRole("tab").map((tab) => tab.textContent)).toEqual([t("pane.terminal_kali"), t("pane.site"), t("pane.origins")]);
  });

  it("counts a mistake down as soon as it is told, and starts the next round with every chance", async () => {
    const chances = (left: number) => t("mistakes.left", { left, allowed: 3 });
    const { page } = openConsole("defence", {}, {}, {
      "GET /api/rounds/96/": () => json(200, { round: 96, matchup: "pvp", phase: "running", players: [] }),
      "GET /api/rounds/96/defence/state/": () => json(200, { phase: "running", objectives: [], mistakes: { counted: true, allowed: 3, left: 3, made: [] } }),
    });
    await vi.waitFor(() => expect(bar()).toContain(chances(3)));
    sendToRound(ROUND, { id: 7, kind: "defence.mistake", body: { mistake: "customer_denied", engine: "waf", version: 2, count: 1, left: 2 } });
    await vi.waitFor(() => expect(bar()).toContain(chances(2)));
    page.rerender(<RoundDefence params={{ round: "96" }} />);
    await vi.waitFor(() => expect(bar()).toContain(chances(3)));
  });
});

describe("the seconds a start takes", () => {
  const START = `POST /api/rounds/${ROUND}/start/`;
  const starting = (seconds: number) => t("lobby.starting_elapsed", { seconds });

  function pass(ms: number) {
    act(() => { vi.advanceTimersByTime(ms); });
  }

  async function pressed() {
    vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"] });
    let answer: (response: Response) => void = () => undefined;
    const opened = openConsole("defence", { phase: "created" }, {}, { [START]: () => new Promise((resolve) => { answer = resolve; }) });
    await vi.waitFor(() => expect(button(t("lobby.start"))).toBeTruthy());
    fireEvent.click(button(t("lobby.start"))!);
    await vi.waitFor(() => expect(opened.calls).toContain(START));
    pass(5_100);
    expect(bar()).toContain(starting(5));
    expect(button(t("lobby.start"))).toBeNull();
    return { ...opened, answer: (response: Response) => answer(response) };
  }

  it("count from the press, also when the server then names a later start", async () => {
    const { shown, calls, answer } = await pressed();
    Object.assign(shown, { phase: "starting", starting_since: fromNow(-1_000) });
    calls.length = 0;
    answer(json(200, { round: ROUND, phase: "starting" }));
    await vi.waitFor(() => expect(calls).toContain(`GET /api/rounds/${ROUND}/`));
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 100)); });
    expect(bar()).toContain(starting(5));
    pass(1_000);
    expect(bar()).toContain(starting(6));
  });

  it("count from 0 again on the press after a refused start", async () => {
    const { answer } = await pressed();
    answer(json(409, { errors: [{ path: "", code: "range_not_ready" }] }));
    await vi.waitFor(() => expect(button(t("lobby.start"))).toBeTruthy());
    fireEvent.click(button(t("lobby.start"))!);
    expect(bar()).toContain(starting(0));
  });
});

describe("a tool that is still opening", () => {
  const overlay = () => screen.getByRole("status").textContent;

  it("counts one wait for a shell, also when its pane is opened again, and holds the keys until the shell is there", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    const first = render(<ShellFrame src="about:blank#kali" title="kali" />);
    expect(overlay()).toBe(t("terminal.connecting", { seconds: 0 }));
    const page = () => document.querySelector("iframe")!.contentDocument!;
    const typed = () => {
      const key = new KeyboardEvent("keydown", { key: "c", cancelable: true, bubbles: true });
      page().body.dispatchEvent(key);
      return key.defaultPrevented;
    };
    await vi.waitFor(() => expect(typed()).toBe(true));
    first.unmount();
    vi.setSystemTime(Date.now() + 3_000);
    render(<ShellFrame src="about:blank#kali" title="kali" />);
    expect(overlay()).toBe(t("terminal.connecting", { seconds: 3 }));
    await vi.waitFor(() => expect(typed()).toBe(true));
    page().body.innerHTML = '<div class="xterm"><div class="xterm-rows">kali@range:~$</div></div>';
    await vi.waitFor(() => expect(screen.queryByRole("status")).toBeNull());
    expect(typed()).toBe(false);
  });

  it("covers Kibana with the seconds of its opening until it has drawn its page", async () => {
    openConsole("defence", {}, {}, { [`GET /api/rounds/${ROUND}/defence/kibana/`]: () => json(200, { space_url: "about:blank#kibana" }) });
    const frame = await screen.findByTitle<HTMLIFrameElement>(t("pane.kibana"));
    expect(overlay()).toBe(t("kibana.opening_for", { seconds: 0 }));
    frame.contentDocument!.body.innerHTML = '<header class="euiHeader"></header>';
    await vi.waitFor(() => expect(screen.queryByRole("status")).toBeNull());
  });

  it("counts the site's opening from the click, while the target's address is still read", async () => {
    openConsole("attack", {}, {}, { [`GET /api/rounds/${ROUND}/attack/state/`]: () => new Promise(() => undefined) });
    fireEvent.click(await screen.findByRole("tab", { name: t("pane.site") }));
    expect(await screen.findByText(t("site.opening_for", { seconds: 0 }))).toBeTruthy();
  });
});
