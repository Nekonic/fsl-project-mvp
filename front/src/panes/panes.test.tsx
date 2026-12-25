import { act, fireEvent, render, screen, waitFor } from "@testing-library/preact";
import { readdirSync, readFileSync } from "node:fs";
import { describe, expect, it, vi } from "vitest";
import { score } from "../../mock/fixtures/result";
import { sendToRound } from "../testing/fakeEventSource";
import { settled } from "../testing/page";
import { ROUND, secondsFromNow, serveRound } from "../testing/round";
import { json, refusal } from "../testing/serve";
import { SignedIn } from "../testing/signedIn";
import { t } from "../strings";
import { ConfirmButton, KeptPane } from "../ui";
import { ProblemText } from "./Brief";
import { rememberWargames } from "../wargame";
import { Kibana, KIBANA_CHECK_EVERY_MS, KIBANA_GIVE_UP_MS, KIBANA_RELOAD_AFTER_MS, KIBANA_REREAD_EVERY_MS } from "./Kibana";
import { addressX, freeSpan, nodeLabel, READABLE_TEXT_PX, readableSizes, sharedScale, zoneCaption } from "./Map";
import { Origins } from "./Origins";
import { Score, ScoreReport } from "./Score";
import { Site } from "./Site";
import { ShellFrame, shellStateOf, TERMINAL_CHECK_EVERY_MS, TERMINAL_RETRY_AFTER_MS, TerminalIds, TerminalKali, TerminalWaf } from "./Terminal";

type Report = Parameters<typeof ScoreReport>[0]["score"];

function cellsOf(text: string): string[] {
  return [...screen.getByText(text).closest("tr")!.querySelectorAll("td")].map((cell) => cell.textContent ?? "");
}

function keysIn(frame: HTMLIFrameElement) {
  const page = frame.contentDocument!;
  Object.defineProperty(page.defaultView, "frameElement", { value: frame });
  return { page, keys: page.body.appendChild(page.createElement("textarea")) };
}

describe("the IP pane", () => {
  const RU = { id: "ru-1", label: "RU", ip: "5.188.10.10", spent_at: null as string | null, spent_by: "" };
  const BR = { id: "br-1", label: "BR", ip: "181.8.0.10", spent_at: null as string | null, spent_by: "" };
  const US = { id: "us-1", label: "US", ip: "3.0.0.10", spent_at: "2026-01-01T00:01:00Z", spent_by: "deny" };
  const wearing = (origin: typeof RU, more = {}) => ({ origin: { id: origin.id, label: origin.label, ip: origin.ip }, left: 2, total: 3, spent: [US.ip], ...more });
  const select = () => screen.getByLabelText<HTMLSelectElement>(t("origins.current"));
  const offered = () => [...select().options].map((one) => one.textContent);

  it("offers the IPs once the round has started, and wears the one chosen when the platform has switched to it", async () => {
    let switched: () => void = () => undefined;
    const served = serveRound({
      round: { phase: "created" },
      state: { origins: [], remaining: { origin: null, left: 0, total: 0, spent: [] } },
      answers: { "POST attack/origins/choose/": () => new Promise((done) => { switched = () => done(json({ origin: wearing(BR).origin, remaining: wearing(BR) })); }) },
    });
    render(<Origins round={ROUND} side="attack" />);
    await waitFor(() => expect(offered()).toEqual(["\u00a0"]));
    expect(screen.queryByText("0 / 0")).toBeNull();
    served.round.phase = "running";
    Object.assign(served.state, { origins: [RU, BR, US], remaining: wearing(RU) });
    sendToRound(ROUND, { id: 1, kind: "round.started" });
    await waitFor(() => expect(offered()).toEqual(["5.188.10.10 러시아", "181.8.0.10 브라질"]));
    fireEvent.change(select(), { target: { value: BR.ip } });
    expect(await screen.findByText(t("origins.switching", { seconds: 0 }))).toBeTruthy();
    expect(select().disabled).toBe(true);
    expect(served.calls.filter(({ call }) => call.startsWith("POST")).map(({ body }) => body)).toEqual([{ ip: BR.ip }]);
    served.answers["GET attack/state/"] = () => new Promise(() => undefined);
    switched();
    await waitFor(() => expect(select().value).toBe(BR.ip));
    expect(select().disabled).toBe(false);
  });

  it("marks the IP in use when it is blocked, and lists the blocked ones newest first with the time and what blocked them", async () => {
    const served = serveRound({ state: { origins: [RU, BR, US], remaining: wearing(RU) } });
    render(<Origins round={ROUND} side="attack" />);
    expect(await screen.findByText("2 / 3")).toBeTruthy();
    expect(screen.queryByText(t("origins.current_spent"))).toBeNull();
    Object.assign(served.state, {
      origins: [US, { ...RU, spent_at: "2026-01-01T00:02:00Z", spent_by: "limit_req" }, BR],
      remaining: wearing(RU, { left: 1, origin_spent: true }),
    });
    sendToRound(ROUND, { id: 1, kind: "origin.spent" });
    expect(await screen.findByText(t("origins.current_spent"))).toBeTruthy();
    expect(screen.getByText("1 / 3")).toBeTruthy();
    expect(offered()).toEqual(["5.188.10.10 러시아", "181.8.0.10 브라질"]);
    expect([...document.querySelectorAll(".spent-line")].map((line) => [...line.children].map((part) => part.textContent))).toEqual([
      [RU.ip, "09:02", "limit_req"], [US.ip, "09:01", "deny"],
    ]);
  });
});

describe("the terminals", () => {
  it("opens no shell before the round runs and says the shells are closed once it has ended", async () => {
    const served = serveRound({ round: { phase: "created" }, answers: { "GET defence/waf/terminal/": () => json({ ws_url: null, ssh: null }) } });
    render(<><TerminalWaf round={ROUND} side="defence" /><TerminalIds round={ROUND} side="defence" /></>);
    await waitFor(() => expect(served.calls.map(({ call }) => call)).toContain("GET "));
    await waitFor(() => expect(screen.getAllByText(t("pane.before_start"))).toHaveLength(2));
    expect(served.calls.filter(({ call }) => call.endsWith("/terminal/"))).toEqual([]);
    served.round.phase = "ended";
    sendToRound(ROUND, { id: 1, kind: "round.ended" });
    await waitFor(() => expect(screen.getAllByText(t("terminal.closed"))).toHaveLength(2));
  });

  it.each([["round", "GET "], ["shell", "/terminal/"]])("says that each shell of the ended round is closed when the read of the %s answers first", async (_what, first) => {
    const later = { answer: () => {} };
    const ended = new Promise<void>((resolve) => { later.answer = resolve; });
    const answered = (call: string, body: () => object) => async () => {
      if (served.round.phase === "ended" && !call.endsWith(first)) await ended;
      return json(body());
    };
    const shell = (box: string) => answered(`GET ${box}/terminal/`, () => ({ ws_url: served.round.phase === "ended" ? null : `about:blank#${box}`, ssh: null }));
    const served = serveRound();
    Object.assign(served.answers, {
      "GET ": answered("GET ", () => served.round),
      ...Object.fromEntries(["attack", "defence/waf", "defence/ids"].map((box) => [`GET ${box}/terminal/`, shell(box)])),
    });
    render(<><TerminalKali round={ROUND} side="attack" /><TerminalWaf round={ROUND} side="defence" /><TerminalIds round={ROUND} side="defence" /></>);
    await waitFor(() => expect(document.querySelectorAll("iframe")).toHaveLength(3));
    served.round.phase = "ended";
    sendToRound(ROUND, { id: 1, kind: "round.ended" });
    await settled();
    later.answer();
    await waitFor(() => expect(screen.getAllByText(t("terminal.closed"))).toHaveLength(3));
    expect(document.querySelectorAll("iframe")).toHaveLength(0);
  });

  it("counts one wait for a shell, also when its pane is opened again, and holds the keys until the shell is there", async () => {
    vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"] });
    const looked = async (ms: number) => {
      await settled();
      act(() => { vi.advanceTimersByTime(ms); });
    };
    const first = render(<ShellFrame src="about:blank#kali" title="kali" />);
    expect(screen.getByRole("status").textContent).toBe(t("terminal.connecting", { seconds: 0 }));
    const page = () => document.querySelector("iframe")!.contentDocument!;
    const held = () => {
      const key = new KeyboardEvent("keydown", { key: "c", cancelable: true, bubbles: true });
      page().body.dispatchEvent(key);
      return key.defaultPrevented;
    };
    await looked(1_000);
    expect(held()).toBe(true);
    first.unmount();
    vi.setSystemTime(Date.now() + 2_000);
    render(<ShellFrame src="about:blank#kali" title="kali" />);
    expect(screen.getByRole("status").textContent).toBe(t("terminal.connecting", { seconds: 3 }));
    await looked(1_000);
    expect(screen.getByRole("status").textContent).toBe(t("terminal.connecting", { seconds: 4 }));
    expect(held()).toBe(true);
    page().body.innerHTML = '<div class="xterm"><div class="xterm-rows">kali@range:~$</div></div>';
    await looked(1_000);
    expect(screen.queryByRole("status")).toBeNull();
    expect(held()).toBe(false);
  });

  it("opens a running shell whose screen is clear, but not one still being reached or one that nothing answers", async () => {
    vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"] });
    const modes = { applicationCursorKeysMode: false };
    const blank = { length: 1, baseY: 0, cursorY: 0, getLine: () => ({ translateToString: () => "" }) };
    render(<ShellFrame src="about:blank#kali" title="kali" />);
    const shown = document.querySelector("iframe")!;
    shown.contentDocument!.body.innerHTML = '<div class="xterm"></div>';
    Object.assign(shown.contentWindow!, { term: { buffer: { active: blank }, modes } });
    const covered = (ms: number) => {
      act(() => { vi.advanceTimersByTime(ms); });
      return screen.queryByRole("status") !== null;
    };
    expect(covered(14_000)).toBe(true);
    modes.applicationCursorKeysMode = true;
    expect(covered(11_000)).toBe(true);
    expect(covered(2_000)).toBe(false);
  });

  it("asks the gateway for a shell again after its error page", () => {
    vi.useFakeTimers();
    render(<ShellFrame src="about:blank#kali" title="kali" />);
    const frame = document.querySelector("iframe")!;
    frame.contentDocument!.body.innerHTML = "<h1>503 Service Temporarily Unavailable</h1>";
    act(() => { vi.advanceTimersByTime(TERMINAL_CHECK_EVERY_MS + TERMINAL_RETRY_AFTER_MS); });
    expect(document.querySelector("iframe")).not.toBe(frame);
    expect(screen.getByRole("status").textContent).toBe(t("terminal.connecting", { seconds: 2 }));
  });

  const XTERM = '<div class="xterm"></div>';

  it.each([
    ["connecting", "a page still loading", "<p>Loading</p>", null],
    ["refused", "the gateway's error page", "<h1>503 Service Temporarily Unavailable</h1>", null],
    ["connecting", "the terminal's own page with a number like an error in its script", "<script>var e={574:1,509:2};</script>", null],
    ["connecting", "an empty screen", XTERM, ["", ""]],
    ["refused", "the browser's own error page", null, null],
    ["output", "typed keys echoed before the prompt", XTERM, ["cat /etc", ""]],
    ["ready", "a prompt", XTERM, ["", "analyst@kali:~$ "]],
    ["ready", "Kali's prompt of two lines", XTERM, ["┌──(kali㉿kali)-[~]", "└─$ "]],
  ])("reads a shell as %s from %s", (state, _what, html, lines) => {
    const page = html === null ? null : document.implementation.createHTMLDocument("shell");
    if (page) page.body.innerHTML = html!;
    const term = lines && { buffer: { active: { length: lines.length, getLine: (row: number) => ({ translateToString: () => lines[row] ?? "" }) } } };
    expect(shellStateOf({ contentDocument: page, contentWindow: { term } } as unknown as HTMLIFrameElement)).toBe(state);
  });

  it.each([1_000, 4_000])("opens 3 s after its first output while a command prints every %d ms", (every) => {
    vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"] });
    const began = Date.now();
    const printed = () => "200 ".repeat(1 + Math.floor((Date.now() - began) / every));
    render(<ShellFrame src={`about:blank#${every}`} title="kali" />);
    const frame = document.querySelector("iframe")!;
    frame.contentDocument!.body.innerHTML = XTERM;
    Object.assign(frame.contentWindow!, { term: { buffer: { active: { length: 1, baseY: 0, cursorY: 0, getLine: () => ({ translateToString: printed }) } } } });
    act(() => { vi.advanceTimersByTime(2_400); });
    expect(screen.queryByRole("status")).toBeTruthy();
    act(() => { vi.advanceTimersByTime(1_500); });
    expect(screen.queryByRole("status")).toBeNull();
  });
});

describe("the Kibana pane", () => {
  const SPACE = { "GET defence/kibana/": () => json({ space_url: "about:blank#kibana" }) };
  const frame = () => document.querySelector("iframe");
  const line = () => document.querySelector(".frame-empty")?.textContent;

  it("opens the round's Kibana with the last search forgotten and its first-run notices closed, and leaves the panels as the defender put them", async () => {
    serveRound({ answers: SPACE });
    localStorage.setItem("discover:searchText", "left over");
    localStorage.setItem("discover:sidebarClosed", "false");
    render(<Kibana round={ROUND} side="defence" />);
    await waitFor(() => expect(frame()?.getAttribute("src")).toBe("about:blank#kibana"));
    const kept = Object.entries(localStorage).filter(([key]) => !key.startsWith("cr."));
    expect(kept).toHaveLength(4);
    expect(kept.filter(([, value]) => value !== "true")).toEqual([["discover:sidebarClosed", "false"]]);
    expect(localStorage.getItem("discover:searchText")).toBeNull();
  });

  it.each(["created", "starting"])("asks for no Kibana while the round is %s, and says that it has not started", async (phase) => {
    const served = serveRound({ round: { phase }, answers: SPACE });
    render(<Kibana round={ROUND} side="defence" />);
    await waitFor(() => expect(line()).toBe(t("pane.before_start")));
    expect(frame()).toBeNull();
    expect(served.called).not.toContain("GET defence/kibana/");
  });

  it.each(["discoverDocTable", "discoverNoResults", "discoverErrorCalloutTitle"])("is covered with the seconds of its opening until its search has answered: %s", async (drawn) => {
    const answered = `<div data-test-subj="${drawn}"></div>`;
    serveRound({ answers: SPACE });
    render(<Kibana round={ROUND} side="defence" />);
    await waitFor(() => expect(frame()).toBeTruthy());
    expect(screen.getByRole("status").textContent).toBe(t("kibana.opening_for", { seconds: 0 }));
    const page = frame()!.contentDocument!.body;
    page.innerHTML = '<header class="euiHeader"></header>';
    await act(() => new Promise((resolve) => setTimeout(resolve, KIBANA_CHECK_EVERY_MS + 100)));
    expect(screen.getByRole("status")).toBeTruthy();
    page.innerHTML = answered;
    await waitFor(() => expect(screen.queryByRole("status")).toBeNull());
  });

  const opened = async () => {
    vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"] });
    serveRound({ answers: SPACE });
    render(<Kibana round={ROUND} side="defence" />);
    await waitFor(() => expect(frame()).toBeTruthy());
    return (ms: number) => act(() => { vi.advanceTimersByTime(ms); });
  };

  it.each([
    ["the browser's own error page", (page: HTMLIFrameElement) => Object.defineProperty(page, "contentDocument", { value: null })],
    ["the gateway's error page", (page: HTMLIFrameElement) => { page.contentDocument!.body.innerHTML = "<h1>502 Bad Gateway</h1>"; }],
  ])("is loaded again by itself over %s", async (_what, fail) => {
    const pass = await opened();
    const first = frame()!;
    fail(first);
    pass(KIBANA_CHECK_EVERY_MS + KIBANA_RELOAD_AFTER_MS);
    pass(KIBANA_CHECK_EVERY_MS);
    expect(frame()).not.toBe(first);
    const second = frame();
    pass(KIBANA_CHECK_EVERY_MS + KIBANA_RELOAD_AFTER_MS);
    expect(frame()).toBe(second);
    second!.contentDocument!.body.innerHTML = '<div data-test-subj="discoverDocTable"></div>';
    pass(KIBANA_CHECK_EVERY_MS);
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("that never draws its page says so and opens again at a press, and shows a page that comes late", async () => {
    const pass = await opened();
    const first = frame();
    pass(KIBANA_GIVE_UP_MS + 2 * KIBANA_CHECK_EVERY_MS);
    expect(screen.getByRole("status").textContent).toContain(t("kibana.unreachable"));
    fireEvent.click(screen.getByText(t("kibana.open_again")));
    expect(frame()).not.toBe(first);
    expect(screen.getByRole("status").textContent).toBe(t("kibana.opening_for", { seconds: 0 }));
    pass(KIBANA_GIVE_UP_MS + 2 * KIBANA_CHECK_EVERY_MS);
    expect(screen.getByText(t("kibana.open_again"))).toBeTruthy();
    frame()!.contentDocument!.body.innerHTML = '<div data-test-subj="discoverDocTable"></div>';
    pass(KIBANA_CHECK_EVERY_MS);
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("that did not answer is asked for again by itself", async () => {
    vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"] });
    const served = serveRound({ answers: { "GET defence/kibana/": () => refusal(503, "kibana_unavailable") } });
    render(<Kibana round={ROUND} side="defence" />);
    await waitFor(() => expect(line()).toBe(t("error.kibana_unavailable")));
    Object.assign(served.answers, SPACE);
    act(() => { vi.advanceTimersByTime(KIBANA_REREAD_EVERY_MS); });
    await waitFor(() => expect(frame()).toBeTruthy());
  });

  it.each([
    ["the defender who joined another's range, until the start", "blue-player", "created", true, true],
    ["the defender who opened the range and read it there", "red-player", "created", true, false],
    ["the defender of a site without customers", "blue-player", "created", false, false],
    ["the defender of a running round", "blue-player", "running", true, false],
  ])("tells the mistake rule to %s: %s, %s", async (_whom, user, phase, customers, told) => {
    rememberWargames([{ id: "w1", customers }]);
    serveRound({ round: { phase }, answers: SPACE });
    render(<SignedIn user={user}><Kibana round={ROUND} side="defence" /></SignedIn>);
    await waitFor(() => expect(document.querySelector(".frame-empty")?.textContent).toBeTruthy());
    expect(document.body.textContent!.includes(t("lobby.mistake_rule"))).toBe(told);
  });

  it("takes no keyboard while another pane is shown", async () => {
    serveRound({ answers: { "GET defence/kibana/": () => json({ space_url: "about:blank" }) } });
    const pane = (shown: boolean) => <KeptPane shown={shown}><Kibana round={ROUND} side="defence" /></KeptPane>;
    const { rerender } = render(pane(false));
    await waitFor(() => expect(frame()).toBeTruthy());
    const { page, keys } = keysIn(frame()!);
    keys.focus();
    expect(page.activeElement).toBe(page.body);
    rerender(pane(true));
    keys.focus();
    expect(page.activeElement).toBe(keys);
  });

  it("stays open on the round's logs once the round has ended", async () => {
    const served = serveRound({ answers: SPACE });
    render(<Kibana round={ROUND} side="defence" />);
    await waitFor(() => expect(frame()).toBeTruthy());
    const opened = frame();
    Object.assign(served.round, { phase: "ended", judge_at: secondsFromNow(30) });
    sendToRound(ROUND, { id: 1, kind: "round.ended" });
    await waitFor(() => expect(served.called.filter((call) => call === "GET ")).toHaveLength(2));
    await settled();
    expect(frame()).toBe(opened);
  });

  const reading = async (phase: string) => {
    vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"] });
    const served = serveRound({ round: { phase }, answers: SPACE });
    render(<Kibana round={ROUND} side="defence" />);
    await waitFor(() => expect(frame()).toBeTruthy());
    const reread = async () => {
      act(() => { vi.advanceTimersByTime(KIBANA_REREAD_EVERY_MS); });
      await settled();
    };
    return { served, reread, reads: () => served.called.filter((call) => call === "GET defence/kibana/").length };
  };

  it("is not asked for again while the round runs", async () => {
    const { reread, reads } = await reading("running");
    await reread();
    expect(reads()).toBe(1);
  });

  it.each([
    ["the range is returned", "allocation_closed", "kibana.closed.range"],
    ["a newer round starts on the range", "round_closed", "kibana.closed.round"],
  ] as const)("left open after the end, keeps its page as it is and says by itself that it is closed when %s", async (_when, code, said) => {
    const { served, reread, reads } = await reading("ended");
    const opened = frame();
    for (const answer of [() => json({ space_url: "about:blank#kibana?_g=(refreshInterval:(pause:!t,value:10000))" }), () => refusal(503, "kibana_unavailable")]) {
      served.answers["GET defence/kibana/"] = answer;
      await reread();
      expect([frame() === opened, frame()?.getAttribute("src")]).toEqual([true, "about:blank#kibana"]);
    }
    served.answers["GET defence/kibana/"] = () => refusal(409, code);
    await reread();
    expect([line(), frame()]).toEqual([t(said), null]);
    await reread();
    expect(reads()).toBe(4);
  });

  it.each([
    ["the range was returned", "allocation_closed", "kibana.closed.range"],
    ["a newer round started on the range", "round_closed", "kibana.closed.round"],
  ] as const)("says in one line that it is closed when %s", async (_when, code, said) => {
    serveRound({ round: { phase: "ended" }, answers: { "GET defence/kibana/": () => refusal(409, code) } });
    render(<Kibana round={ROUND} side="defence" />);
    await waitFor(() => expect(line()).toBe(t(said)));
    expect(frame()).toBeNull();
  });
});

describe("the score", () => {
  const lost = (name: string, more: object) => ({ key: name, name, attributed_marker: null, penalty: false, fell_at: "2026-01-01T03:04:12Z", ...more });
  const objectives = {
    lost: [lost("Taken", {}), lost("Taken by the rule", { penalty: true })],
    kept: [{ key: "Kept", name: "Kept" }],
  };
  const report = (more: object) => ({ ...score, objectives, free_actions: { by_origin: [] }, mistakes: [], pending: false, ...more }) as unknown as Report;

  it("marks each objective taken with its time, a penalty by its name, and each one kept as not taken, which reads as no failure", () => {
    render(<ScoreReport score={report({})} />);
    expect(["Taken", "Taken by the rule", "Kept"].map(cellsOf)).toEqual([
      ["Taken", t("mark.yes"), "12:04:12"],
      ["Taken by the rule", t("objective.lost_by_penalty"), ""],
      ["Kept", t("mark.no"), ""],
    ]);
    expect((["mark.yes", "mark.no"] as const).map((mark) => screen.getByText(t(mark)).className)).toEqual(["tone-danger strong", "tone-ok strong"]);
  });

  it("leaves what was kept unmarked where the record was kept before its judge", () => {
    render(<ScoreReport score={report({})} incomplete />);
    expect(["Taken", "Kept"].map((name) => cellsOf(name)[1])).toEqual([t("mark.yes"), ""]);
  });

  it("leaves the time column out when no objective fell", () => {
    render(<ScoreReport score={report({ objectives: { lost: [], kept: objectives.kept } })} />);
    expect(screen.getAllByRole("columnheader").map((head) => head.textContent)).toEqual([t("result.objective"), t("result.achieved")]);
  });

  it.each([
    ["how long until the judge", 95, t("score.judge_in", { seconds: 95 })],
    ["how long the judge has run", -10, t("score.judging_for", { seconds: 10 })],
    ["only that it waits while no time is known", null, t("score.pending")],
  ])("shows no mark before the judge and says %s", (_what, seconds, said) => {
    vi.useFakeTimers({ toFake: ["Date"] });
    render(<ScoreReport score={report({ pending: true })} judgeAt={seconds === null ? null : secondsFromNow(seconds)} />);
    expect(["Taken", "Kept"].map(cellsOf)).toEqual([["Taken", "", ""], ["Kept", "", ""]]);
    expect(screen.getByText(said)).toBeTruthy();
  });

  it("is read again when the stream says the round was judged", async () => {
    let pending = true;
    serveRound({ round: { phase: "ended" }, answers: { "GET score/": () => json(report({ pending })) } });
    render(<Score round={ROUND} side="defence" />);
    await screen.findByText(t("score.pending"));
    pending = false;
    sendToRound(ROUND, { id: 9, kind: "round.judged" });
    await waitFor(() => expect(cellsOf("Taken")[1]).toBe(t("mark.yes")));
  });

  const origin = (ip: string, more: object) => ({ ip, actions: 0, refused: 0, cases: 0, case_refused: 0, requests: 9, rule_refused: 4, denied: 1, limited: 0, ...more });

  it("counts each origin's requests and refusals, says when and how it was lost, and guesses nothing an old record lacks", () => {
    const by_origin = [
      origin("5.188.10.10", { spent_at: "2026-01-01T06:30:00Z", spent_by: "deny", limited: 3 }),
      origin("181.8.0.10", { spent_at: "2026-01-01T06:31:00Z", spent_by: "player" }),
      origin("3.0.0.10", { requests: null, rule_refused: null, denied: null, limited: null }),
    ];
    render(<ScoreReport score={report({ free_actions: { by_origin } })} />);
    expect(by_origin.map(({ ip }) => cellsOf(ip).slice(1))).toEqual([
      ["9", "4", "1", "3", "15:30 deny"],
      ["9", "4", "1", "0", `15:31 ${t("result.spent_by.player")}`],
      ["", "", "", "", ""],
    ]);
  });

  it("counts no refusal before the judge, which reads the last of them", () => {
    render(<ScoreReport score={report({ pending: true, free_actions: { by_origin: [origin("5.188.10.10", { limited: 2 })] } })} />);
    expect(cellsOf("5.188.10.10")).toEqual(["5.188.10.10", "9", "", ""]);
  });

  it.each([
    ["no limit_req column when limit_req refused nothing", [origin("5.188.10.10", { spent_at: "2026-01-01T06:30:00Z", spent_by: "deny" })], [t("requests.rule_refused"), t("requests.denied"), t("score.col.spent")]],
    ["no column of the blocked when no origin was blocked", [origin("5.188.10.10", {})], [t("requests.label"), t("requests.rule_refused"), t("requests.denied")]],
    ["no table when no origin sent anything", [], []],
  ])("has %s", (_what, by_origin, last) => {
    render(<ScoreReport score={report({ free_actions: { by_origin } })} />);
    const table = document.querySelector(".score-origins");
    expect([...table?.querySelectorAll("th") ?? []].slice(-3).map((head) => head.textContent)).toEqual(last);
  });

  it("lists each mistake under its number with the engine and what it refused, and no more than an old record kept", () => {
    const mistakes = [
      { kinds: ["customer_refused"], engine: "waf", at: "2026-12-01T15:47:00Z", addresses: ["175.192.0.11"], requests: [] },
      { kinds: ["customer_denied", "replay_refused"], engine: "waf", at: "2026-12-01T15:48:00Z", addresses: ["73.0.0.11"], requests: ["GET /search/?q=hello"] },
      { kinds: ["replay_refused"], engine: "waf", at: "2026-12-01T15:49:00Z", addresses: [], requests: [] },
      { kinds: ["replay_refused"], engine: "ids", at: "2026-12-01T15:50:00Z", addresses: [], requests: [] },
    ];
    render(<ScoreReport score={report({ mistakes, mistakes_allowed: 3 })} />);
    for (const line of [
      `1. 00:47 ${t("mistakes.customer_refused")}: 175.192.0.11`,
      `2. 00:48 ${t("mistakes.customer_denied")}: 73.0.0.11`,
      `2. 00:48 ${t("mistakes.replay_refused")}: GET /search/?q=hello`,
      `3. 00:49 ${t("mistakes.replay_refused")}`,
      `4. 00:50 ${t("mistakes.ids_alerted")}`,
    ]) expect(screen.getByText(line)).toBeTruthy();
  });
});

describe("the site pane", () => {
  const HOST = "w1.range.fsl.aps.or.kr";
  const request = (id: number, path: string) => ({ id, at: "2026-01-01T00:00:00Z", method: "GET", url: `https://${HOST}${path}`, status: 200 });
  const address = () => screen.getByLabelText<HTMLInputElement>(t("site.address"));
  const frame = () => screen.getByTitle<HTMLIFrameElement>(t("pane.site"));

  async function openSite(requests: () => unknown[] = () => []) {
    const served = serveRound({ answers: { "GET site/requests/": () => json(requests()) } });
    render(<SignedIn user="red-player"><Site round={ROUND} side="attack" /></SignedIn>);
    await waitFor(() => expect(frame()).toBeTruthy());
    return served;
  }

  it("opens the target under the console's own address in a frame that runs no script", async () => {
    await openSite();
    expect(frame().getAttribute("src")).toBe(`/site/${ROUND}/${HOST}/`);
    expect(frame().getAttribute("sandbox")?.split(" ").sort()).toEqual(["allow-forms", "allow-same-origin"]);
  });

  it("says in one line that the round has not started or has ended, and opens the target by itself at the start", async () => {
    const served = serveRound({ round: { phase: "starting" }, answers: { "GET site/requests/": () => json([]) } });
    render(<SignedIn user="red-player"><Site round={ROUND} side="attack" /></SignedIn>);
    expect(await screen.findByText(t("pane.before_start"))).toBeTruthy();
    expect(screen.queryByTitle(t("pane.site"))).toBeNull();
    served.round.phase = "running";
    sendToRound(ROUND, { id: 1, kind: "round.started" });
    await waitFor(() => expect(frame().getAttribute("src")).toBe(`/site/${ROUND}/${HOST}/`));
    served.round.phase = "ended";
    sendToRound(ROUND, { id: 2, kind: "round.ended" });
    expect(await screen.findByText(t("site.closed"))).toBeTruthy();
    expect(screen.queryByTitle(t("pane.site"))).toBeNull();
  });

  it("counts the seconds of its opening while the target's address is still read", async () => {
    serveRound({ answers: { "GET attack/state/": () => new Promise(() => undefined) } });
    render(<SignedIn user="red-player"><Site round={ROUND} side="attack" /></SignedIn>);
    expect(await screen.findByText(t("site.opening_for", { seconds: 0 }))).toBeTruthy();
  });

  it("goes where the learner types, and shows the address the page went to as a browser does", async () => {
    await openSite();
    fireEvent.input(address(), { target: { value: "search/?q=1' OR '1'='1&next=/" } });
    fireEvent.keyDown(address(), { key: "Enter" });
    expect(frame().getAttribute("src")).toBe(`/site/${ROUND}/${HOST}/search/?q=1%27%20OR%20%271%27=%271&next=/`);
    expect(address().value).toBe(`https://${HOST}/search/?q=1' OR '1'='1&next=/`);
    Object.defineProperty(frame(), "contentWindow", { value: { location: { pathname: `/site/${ROUND}/${HOST}/posts/2/`, search: "?q=%EB%AA%A8" } } });
    fireEvent.load(frame());
    await waitFor(() => expect(address().value).toBe(`https://${HOST}/posts/2/?q=모`));
  });

  it("lists the requests sent to the target newest first, and adds the later ones once", async () => {
    let answer = [request(1, "/"), request(2, "/search/?q=모니터 받침대")];
    await openSite(() => answer);
    const listed = () => [...document.querySelectorAll("tbody tr")].map((row) => row.children[1]?.textContent);
    await waitFor(() => expect(listed()).toEqual(["GET /search/?q=모니터 받침대", "GET /"]));
    answer = [request(3, "/login/")];
    sendToRound(ROUND, { id: 1, kind: "action.sent" }, { id: 2, kind: "action.sent" });
    await waitFor(() => expect(listed()).toEqual(["GET /login/", "GET /search/?q=모니터 받침대", "GET /"]));
  });
});

describe("the map", () => {
  it("keeps every label at least 12 px on the screen however far it is zoomed out", () => {
    const sizes = { text: 14, zoneText: 13, addressText: 12 };
    expect(readableSizes(sizes, 1)).toEqual(sizes);
    expect(Object.values(readableSizes(sizes, 0.5)).map((size) => size * 0.5)).toEqual([READABLE_TEXT_PX, READABLE_TEXT_PX, READABLE_TEXT_PX]);
  });

  it.each([
    ["where it is when clear of both icons", 762, 80, 762],
    ["in the gap between the icons when it runs over one", 700, 80, 749],
    ["nowhere when it is wider than the gap", 700, 200, null],
  ])("puts an address label %s", (_where, home, width, at) => {
    expect(addressX(home, "left", width, freeSpan([{ from: 608, to: 640 }, { from: 778, to: 810 }]))).toBe(at);
  });

  it.each([
    ["a zone in Korean with its subnet", zoneCaption({ caption: "database", subnet: "10.0.3.0/24" } as never), "DB존 10.0.3.0/24"],
    ["a device in Korean", nodeLabel({ kind: "router", name: "router" } as never), "라우터"],
    ["address labels smaller where one does not fit", sharedScale([{ width: 50, free: 80 }, { width: 100, free: 80 }]), 0.8],
  ])("shows %s", (_what, shown, said) => {
    expect(shown).toBe(said);
  });

  it("reads only sizes and colours the theme declares", () => {
    const symbols = readdirSync("src/panes/map-symbols").filter((name) => name.endsWith(".svg")).map((name) => readFileSync(`src/panes/map-symbols/${name}`, "utf-8"));
    const read = new Set([readFileSync("src/panes/Map.tsx", "utf-8"), ...symbols].flatMap((text) => text.match(/--map-[\w-]+/g) ?? []));
    const declared = readFileSync("src/theme/tokens.css", "utf-8");
    expect([...read].filter((name) => !declared.includes(`${name}:`))).toEqual([]);
  });
});

it("shows a problem's summary over its text with the headings, lists and links of it, and markup in it as text", () => {
  const body = "First line\nRules <i>line</i>\n\n## Tools\n- WAF\n- OWASP WSTG (https://owasp.org/guide/)\nLast line\n**Reading**";
  render(<ProblemText problem={{ title: "", summary: "The summary", body }} />);
  expect(screen.getByText("The summary")).toBeTruthy();
  expect([...document.querySelector(".written")!.children].map((block) => [block.tagName, block.textContent])).toEqual([
    ["P", "First line\nRules <i>line</i>"], ["H4", "Tools"], ["UL", "WAFOWASP WSTG (https://owasp.org/guide/)"], ["P", "Last line"], ["H4", "Reading"],
  ]);
  const link = screen.getByRole("link");
  expect([link.getAttribute("href"), link.getAttribute("target")]).toEqual(["https://owasp.org/guide/", "_blank"]);
});

it("asks a second press of a button that cannot be undone, and forgets the first on a press elsewhere or Escape", () => {
  const done = vi.fn();
  render(<><ConfirmButton confirm="Sure" onConfirm={done}>Return</ConfirmButton><p>Elsewhere</p></>);
  const press = (name: string) => {
    fireEvent.pointerDown(screen.getByRole("button", { name }));
    fireEvent.click(screen.getByRole("button", { name }));
  };
  press("Return");
  fireEvent.pointerDown(screen.getByText("Elsewhere"));
  press("Return");
  fireEvent.keyDown(window, { key: "Escape" });
  press("Return");
  expect(done).not.toHaveBeenCalled();
  press("Sure");
  expect(done).toHaveBeenCalledTimes(1);
});
