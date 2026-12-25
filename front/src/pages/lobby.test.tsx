import { act, fireEvent, render, screen } from "@testing-library/preact";
import { describe, expect, it, vi } from "vitest";
import { HEARTBEAT_EVERY_MS } from "../api/follow";
import { t, tFor } from "../strings";
import { allocationStream, sayOn, sendToRound } from "../testing/fakeEventSource";
import { buttons, press as pressIn, settled, type } from "../testing/page";
import { human, secondsFromNow } from "../testing/round";
import { json, nothing, refusal, serve, type Answer } from "../testing/serve";
import { SignedIn } from "../testing/signedIn";
import { rememberWargames } from "../wargame";
import { REREAD_AFTER_MS, RoundLobby } from "./RoundLobby";

const LEARNER = { user: "learner-one", staff: false };
const STAFF = { user: "admin", staff: true };

const agent = (side: string, more = {}) => ({ side, client: "bot", username: null, bot_name: "", step: "2", bot_run: "running", left_of_round_s: null, ...more });
const MINE = [human("attack", "rival"), human("defence", "learner-one")];
const round = (more = {}) => ({ round: 81, wargame: "w1", problem: null, problem_title: null, matchup: "pvp", phase: "created", ending: false, starting_since: null, players: MINE, ...more });
const problem = (id: number, more = {}) => ({ id, time_limit_s: 1_800, wargame: "w1", title: `Problem ${id}`, summary: "", bot_steps: ["2", "3"], sets_rule_engine: false, ...more });
const step = (id: string) => ({ id, attack: { pace: { window_s: 60, per_window: Number(id) } }, defence: { pace: { window_s: 60, per_window: 1 } } });

function openRange({ range = {}, answers = {}, me = LEARNER, search = "" }: { range?: object; answers?: Record<string, Answer>; me?: typeof LEARNER; search?: string } = {}) {
  history.replaceState(null, "", `/allocations/70${search}`);
  const shown = {
    allocation: 70, wargame: "w1", slot: 4, ready: true, objective_fallen: false, opened: "2026-01-01T00:00:00Z", expires_at: secondsFromNow(1_800),
    closed: null, closed_reason: "", ended_rounds: 0, objectives: [], rounds: [] as object[], ...range,
  };
  const { answers: given, called } = serve({
    "GET /api/allocations/70/": () => json(shown),
    "POST /api/allocations/70/heartbeat/": () => json({ expires_at: shown.expires_at }),
    "GET /api/bot-steps/": () => json(["1", "2", "3"].map(step)),
    "GET /api/accounts/": () => json(["blue-one", "learner-one", "red-one"].map((username) => ({ username }))),
    "GET /api/problems/": () => json([problem(6), problem(7)]),
    ...answers,
  }, "", (body, call) => {
    const read = /^GET \/api\/problems\/(\d+)\/$/.exec(call);
    return read ? json({ ...problem(Number(read[1])), body: `Situation of ${read[1]} <b>here</b>` }) : nothing(body, call);
  });
  const page = render(<SignedIn {...me}><RoundLobby params={{ allocation: "70" }} /></SignedIn>);
  return { called, shown, given, page };
}

const button = (label: string) => buttons(document.body, label)[0];
const press = (label: string) => vi.waitFor(() => pressIn(document.body, label));
const text = () => document.body.textContent ?? "";

function later<T>() {
  let settle: (value: T) => void = () => undefined;
  const answer = new Promise<T>((resolve) => { settle = resolve; });
  return { answer, settle: (value: T) => settle(value) };
}

describe("a range", () => {
  it("is read anew when its page is opened again while the read of the page before is still out", async () => {
    const READ = "GET /api/allocations/70/";
    const { called, page } = openRange({ answers: { [READ]: () => new Promise(() => undefined) } });
    await vi.waitFor(() => expect(called).toContain(READ));
    page.unmount();
    openRange();
    expect(await screen.findByText("w1", { selector: "h1" })).toBeTruthy();
  });

  it("is held while its page is open but read only once, and no longer held once the page is left", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    const { called, page } = openRange();
    const beats = () => called.filter((call) => call.endsWith("/heartbeat/")).length;
    await vi.waitFor(() => expect(beats()).toBe(1));
    vi.advanceTimersByTime(HEARTBEAT_EVERY_MS);
    await settled();
    expect(beats()).toBe(2);
    expect(called.filter((call) => call === "GET /api/allocations/70/")).toHaveLength(1);
    page.unmount();
    vi.advanceTimersByTime(HEARTBEAT_EVERY_MS * 3);
    expect(beats()).toBe(2);
  });

  it("shows how long it has been in the making, until its stream says that it is ready", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(Date.parse("2026-01-01T00:03:12Z"));
    const { shown } = openRange({ range: { ready: false }, search: "?problem=7&matchup=pvp" });
    expect(await screen.findByText(t("lobby.preparing_elapsed", { elapsed: "03:12" }))).toBeTruthy();
    await vi.waitFor(() => expect(button(t("lobby.create_submit"))?.disabled).toBe(true));
    shown.ready = true;
    sayOn(allocationStream(70), { ready: true, closed: false, settled: false });
    await vi.waitFor(() => expect(button(t("lobby.create_submit"))?.disabled).toBe(false));
    expect(text()).not.toContain("03:12");
  });

  it("counts down to the deadline its last heartbeat moved, which is sent at once when the range is ready", async () => {
    vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"] });
    const { shown } = openRange({ range: { ready: false, expires_at: secondsFromNow(300) }, answers: {
      "POST /api/allocations/70/heartbeat/": () => json({ expires_at: secondsFromNow(shown.ready ? 1_800 : 300) }),
    } });
    await screen.findByText(t("lobby.expires_in", { minutes: 5 }));
    shown.ready = true;
    sayOn(allocationStream(70), { ready: true, closed: false, settled: false });
    await screen.findByText(t("lobby.expires_in", { minutes: 30 }));
    for (let minute = 0; minute < 10; minute += 1) {
      vi.advanceTimersByTime(HEARTBEAT_EVERY_MS);
      await settled();
    }
    expect(text()).toContain(t("lobby.expires_in", { minutes: 30 }));
  });

  it("that staff returned says so at its next heartbeat", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    const { shown, given } = openRange();
    await screen.findByText(t("lobby.expires_in", { minutes: 30 }));
    Object.assign(shown, { closed: "2026-01-01T00:05:00Z", closed_reason: "operator" });
    given["POST /api/allocations/70/heartbeat/"] = () => refusal(409, "allocation_closed");
    vi.advanceTimersByTime(HEARTBEAT_EVERY_MS);
    await screen.findByText(t("lobby.closed"));
    expect(text()).not.toContain(t("lobby.expires_in", { minutes: 30 }));
  });

  it("says that it could not be built, and is held no more", async () => {
    const { called } = openRange({ range: { ready: false, closed: "2026-01-01T00:05:00Z", closed_reason: "range_build_failed" } });
    expect(await screen.findByText(t("lobby.build_failed"))).toBeTruthy();
    expect(called).not.toContain("POST /api/allocations/70/heartbeat/");
  });

  it("warns that a running round ends with it, and shows both ending until it is returned", async () => {
    const closed = later<Response>();
    openRange({ range: { rounds: [round({ phase: "running" })] }, answers: { "POST /api/allocations/70/close/": () => closed.answer } });
    await press(t("lobby.close"));
    expect(screen.getByText(t("lobby.close_warning_running", { round: 81 }))).toBeTruthy();
    await press(t("lobby.close_confirm"));
    expect(await screen.findByText(t("lobby.closing_elapsed", { seconds: 0 }))).toBeTruthy();
    expect(screen.getByText(t("phase.ending"))).toBeTruthy();
    expect(button(t("lobby.end"))).toBeUndefined();
    closed.settle(json({}));
    await vi.waitFor(() => expect(location.pathname).toBe("/"));
  });
});

describe("a round on the range page", () => {
  const START = [t("lobby.start"), null];
  const DISCARD = [t("lobby.discard"), null];
  const END = [t("lobby.end"), null];
  const RED = [t("page.attack"), "/rounds/81/attack"];
  const BLUE = [t("page.defence"), "/rounds/81/defence"];

  it.each([
    ["waits for its empty seat", { players: [human("attack", null), human("defence", "learner-one")] }, t("lobby.awaiting_seat", { seat: t("col.attack_player") }), [DISCARD]],
    ["can start once both seats are filled", {}, t("phase.created"), [START, BLUE, DISCARD]],
    ["counts an Agent's seat as filled", { matchup: "def_vs_bot", problem_title: "Draft", players: [agent("attack"), MINE[1]] }, t("phase.created"), [START, BLUE, DISCARD]],
    ["opens both consoles in a sandbox", { matchup: "sandbox", players: [human("attack", "learner-one"), human("defence", "learner-one")] }, t("phase.created"), [START, RED, BLUE, DISCARD]],
    ["opens the player's own console while it runs", { phase: "running" }, t("phase.running"), [BLUE, END]],
    ["cannot be ended twice", { phase: "running", ending: true }, t("phase.ending"), [BLUE]],
  ])("%s, and no other round is made beside it", async (_name, more, state, actions) => {
    openRange({ range: { rounds: [round(more)] } });
    const row = (await screen.findByText("81")).closest("tr")!;
    const cells = [...row.querySelectorAll("td")];
    expect(cells.at(-2)?.textContent).toBe(state);
    expect([...cells.at(-1)!.querySelectorAll("a, button")].map((one) => [one.textContent, one.getAttribute("href")])).toEqual(actions);
    expect(row.textContent).toContain(tFor("matchup", (more as { matchup?: string }).matchup ?? "pvp"));
    if ("problem_title" in more) expect(row.textContent).toContain("Draft");
    expect(cells.slice(0, -1).flatMap((cell) => [...cell.querySelectorAll("button")])).toEqual([]);
    expect(button(t("lobby.create_submit"))).toBeUndefined();
  });

  it("says that its Agent stopped before the round ended, as soon as its stream tells", async () => {
    const { shown } = openRange({ range: { rounds: [round({ phase: "running", players: [agent("attack"), MINE[1]] })] } });
    await screen.findByText(t("bot_run.running"));
    shown.rounds = [round({ phase: "running", players: [agent("attack", { bot_run: "finished", left_of_round_s: 600 }), MINE[1]] })];
    await vi.waitFor(() => sendToRound(81, { id: 4, kind: "player.bot_run", body: { side: "attack", status: "finished" } }));
    expect(await screen.findByText(`${t("bot_run.finished")}, ${t("bot.stopped_early")}`)).toBeTruthy();
  });

  it("cannot be started while its range is not ready", async () => {
    openRange({ range: { ready: false, rounds: [round()] } });
    expect((await screen.findByRole<HTMLButtonElement>("button", { name: t("lobby.start") })).disabled).toBe(true);
  });

  it("offers its empty seat to one who has none, and seats them", async () => {
    const { shown } = openRange({
      range: { rounds: [round({ players: [human("attack", "rival"), human("defence", null)] })] },
      answers: {
        "POST /api/rounds/81/players/defence/join/": () => {
          shown.rounds = [round()];
          return json(MINE[1]);
        },
      },
    });
    await press(t("home.join_side", { side: t("side.defence"), ro: "로" }));
    expect(await screen.findByRole("button", { name: t("lobby.start") })).toBeTruthy();
  });

  it("takes a seated learner to their console as soon as the round they started runs", async () => {
    openRange({ range: { rounds: [round()] }, answers: { "POST /api/rounds/81/start/": () => json({ round: 81, phase: "running" }) } });
    await press(t("lobby.start"));
    await vi.waitFor(() => expect(location.pathname).toBe("/rounds/81/defence"));
  });

  it("is shown starting from the press on, also while the range still says it waits", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    const started = later<Response>();
    const { called } = openRange({ me: STAFF, range: { rounds: [round()] }, answers: { "POST /api/rounds/81/start/": () => started.answer } });
    await press(t("lobby.start"));
    const starting = () => [t("phase.starting"), t("lobby.starting_elapsed", { seconds: 0 })].every((one) => screen.queryByText(one)) && !button(t("lobby.start"));
    expect(starting()).toBe(true);
    const reads = () => called.filter((call) => call === "GET /api/allocations/70/").length;
    const before = reads();
    started.settle(json({ round: 81, phase: "running" }));
    await vi.waitFor(() => expect(reads()).toBeGreaterThan(before));
    await vi.waitFor(() => expect(starting()).toBe(true));
  });

  it("waits again after a refused start, under each line the tool refused, until it is discarded, which says why when it is refused too", async () => {
    const before = round({ round: 80, phase: "ended" });
    const refused = [11, 14].map((line) => ({ path: "/var/lib/suricata/rules/local.rules", code: "suricata_syntax", line, params: { message: `detect-parse: line ${line}`, sensor: "cr-ids" } }));
    const answered = later<Response>();
    const discards = [refusal(409, "round_started")];
    const { shown } = openRange({
      range: { rounds: [before, round()] },
      answers: {
        "POST /api/rounds/81/start/": () => {
          shown.rounds = [before, round({ phase: "starting" })];
          return answered.answer;
        },
        "POST /api/rounds/81/discard/": () => {
          const refused = discards.shift();
          if (!refused) shown.rounds = [before];
          return refused ?? json(undefined, 204);
        },
      },
    });
    await press(t("lobby.start"));
    await vi.waitFor(() => sendToRound(81, { id: 1, kind: "round.starting" }));
    expect((await screen.findByRole<HTMLButtonElement>("button", { name: t("lobby.end") })).disabled).toBe(true);
    shown.rounds = [before, round()];
    answered.settle(json({ errors: refused }, 422));
    await screen.findByRole("button", { name: t("lobby.start") });
    expect(screen.getByText(t("phase.created"))).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toBe(refused.map((one) => t("error.at_file_line", { file: "local.rules", line: one.line, message: t("error.suricata_syntax") }) + one.params.message).join(""));
    const discard = async () => {
      await press(t("lobby.discard"));
      await press(t("lobby.discard_confirm"));
    };
    await discard();
    await vi.waitFor(() => expect(screen.getByRole("alert").textContent).toBe(t("error.round_started")));
    expect(screen.getByText("81")).toBeTruthy();
    await discard();
    await vi.waitFor(() => expect(screen.queryByText("81")).toBeNull());
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("counts a start from its own press, not from the refused one before it", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    const answers = [refusal(503, "range_unavailable")];
    openRange({ me: STAFF, range: { rounds: [round()] }, answers: { "POST /api/rounds/81/start/": () => answers.shift() ?? new Promise(() => undefined) } });
    await press(t("lobby.start"));
    expect((await screen.findByRole("alert")).textContent).toBe(t("error.range_unavailable"));
    vi.setSystemTime(Date.now() + 5_000);
    await press(t("lobby.start"));
    expect(await screen.findByText(t("lobby.starting_elapsed", { seconds: 0 }))).toBeTruthy();
  });

  it("says why the last thing asked of it was refused", async () => {
    const { shown } = openRange({
      range: { rounds: [round({ players: [human("attack", "rival"), human("defence", null)] })] },
      answers: {
        "POST /api/rounds/81/players/defence/join/": () => refusal(409, "player_taken"),
        "POST /api/rounds/81/discard/": () => Promise.reject(new TypeError("offline")),
        "POST /api/rounds/81/end/": () => refusal(409, "round_closed"),
      },
    });
    const told = (key: "error.player_taken" | "error.network" | "error.round_closed") => vi.waitFor(() => expect(screen.getByRole("alert").textContent).toBe(t(key)));
    await press(t("lobby.discard"));
    await press(t("lobby.discard_confirm"));
    await told("error.network");
    await press(t("home.join_side", { side: t("side.defence"), ro: "로" }));
    await told("error.player_taken");
    shown.rounds = [round({ phase: "running" })];
    sendToRound(81, { id: 1, kind: "round.started" });
    await press(t("lobby.end"));
    await press(t("lobby.end_confirm"));
    await told("error.round_closed");
  });

  it("is ended on the second press", async () => {
    const { called, shown } = openRange({
      range: { rounds: [round({ phase: "running" })] },
      answers: {
        "POST /api/rounds/81/end/": () => {
          shown.rounds = [round({ phase: "ended" })];
          return json({});
        },
      },
    });
    await press(t("lobby.end"));
    expect(called).not.toContain("POST /api/rounds/81/end/");
    await press(t("lobby.end_confirm"));
    expect((await screen.findByText(t("round.see_result"))).closest("a")?.getAttribute("href")).toBe("/rounds/81/result");
  });
});

const CREATE = "POST /api/allocations/70/rounds/";
const START = "POST /api/rounds/82/start/";
const ME = { username: "learner-one" };
const OPEN = { open: true };
const checked = (name: string) => document.querySelector<HTMLInputElement>(`input[name=${name}]:checked`)?.value;
const labelled = (name: string) => [...document.querySelectorAll(`input[name=${name}]`)].map((one) => one.closest("label")?.textContent);
const choose = (name: string, value: string) => fireEvent.click(document.querySelector(`input[name=${name}][value="${value}"]`)!);
const enabled = async (label: string) => {
  await vi.waitFor(() => expect(button(label)?.disabled).toBe(false));
  return button(label)!;
};

function making(given: Parameters<typeof openRange>[0] = {}) {
  const posted: unknown[] = [];
  const opened = openRange({
    ...given,
    answers: {
      [CREATE]: (sent) => {
        posted.push(sent);
        opened.shown.rounds = [round({ round: 82 })];
        return json({ round: 82, players: [], bot_tokens: {} }, 201);
      },
      [START]: () => json({ round: 82, phase: "running" }),
      ...given.answers,
    },
  });
  return { ...opened, posted };
}

describe("a problem on its range", () => {
  it.each<[string, string, object[], string, string, object]>([
    ["the problem the learner defends", "?problem=7&matchup=def_vs_bot", [problem(7)], "3", "/rounds/82/defence", { matchup: "def_vs_bot", problem: 7, players: { attack: { bot: { step: "3" } }, defence: ME } }],
    ["a problem alone in its wargame, which the learner defends unless they say otherwise", "", [problem(6)], "2", "/rounds/82/defence", { matchup: "def_vs_bot", problem: 6, players: { attack: { bot: { step: "2" } }, defence: ME } }],
    ["the problem the learner attacks", "?problem=8&matchup=atk_vs_bot", [problem(8)], "2", "/rounds/82/attack", { matchup: "atk_vs_bot", problem: 8, players: { attack: ME, defence: { bot: { step: "2" } } } }],
  ])("is made, started and opened in the learner's console by one press: %s", async (_name, search, listed, level, console, body) => {
    const { called, posted } = making({ search, answers: { "GET /api/problems/": () => json(listed) } });
    await enabled(t("lobby.start"));
    choose("step", level);
    fireEvent.click(await enabled(t("lobby.start")));
    await vi.waitFor(() => expect(location.pathname).toBe(console));
    expect(posted).toEqual([body]);
    expect(called.filter((call) => call.startsWith("POST /api/rounds/"))).toEqual([START]);
  });

  it.each([
    ["defended", "?problem=7", "lobby.objectives.attacker"],
    ["attacked", "?problem=6&matchup=atk_vs_bot", "lobby.objectives"],
  ] as const)("is titled by its own title beside its text, its objectives, its time limit and its levels, and asks how, on which side and at which level it is played: %s", async (_name, search, heading) => {
    openRange({ search, range: { objectives: [{ key: "admin", name: "Admin account" }] } });
    const id = search.slice(9, 10);
    expect(await screen.findByText(`Situation of ${id} <b>here</b>`)).toBeTruthy();
    expect(document.querySelector("h1")?.textContent).toBe(`Problem ${id}`);
    for (const shown of [t(heading), "Admin account", t("lobby.time_limit"), t("lobby.expires_in", { minutes: 30 })]) expect(screen.getAllByText(shown)).toBeTruthy();
    const other = search === "?problem=7" ? "defence" : "attack";
    await vi.waitFor(() => expect([...document.querySelectorAll("input[name=step]")].map((level) => level.closest("label")?.textContent)).toEqual(["2", "3"].map((step) =>
      tFor("bot_step", step) + tFor("lobby.step_pace", other === "defence" ? "attack" : "defence", { minutes: 1, count: other === "defence" ? step : 1 }))));
    expect(["mode", "seat"].map(labelled)).toEqual([[t("matchup.pvp"), t("lobby.player.bot"), t("matchup.sandbox")], [t("side.attack"), t("side.defence")]]);
    expect(document.querySelectorAll("select")).toHaveLength(0);
  });

  it("stays as a round that waits when its start is refused, under the reason", async () => {
    making({ search: "?problem=7", answers: { [START]: () => refusal(503, "range_unavailable") } });
    fireEvent.click(await enabled(t("lobby.start")));
    expect((await screen.findByRole("alert")).textContent).toBe(t("error.range_unavailable"));
    expect(screen.getByText("82")).toBeTruthy();
    expect([button(t("lobby.start")), button(t("lobby.discard"))].every(Boolean)).toBe(true);
    expect(location.pathname).toBe("/allocations/70");
  });

  it("comes back to 시작 and 삭제 on its own when the start and the read after it are both lost", async () => {
    let away = false;
    const { shown, given } = openRange({ search: "?problem=7&matchup=def_vs_bot", answers: {
      "POST /api/allocations/70/rounds/": () => json({ round: 82, players: [], bot_tokens: {} }, 201),
      "POST /api/rounds/82/start/": () => {
        away = true;
        return refusal(502, "server_error");
      },
    } });
    given["GET /api/allocations/70/"] = () => (away ? refusal(502, "server_error") : json(shown));
    await vi.waitFor(() => expect(button(t("lobby.start"))?.disabled).toBe(false));
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    pressIn(document.body, t("lobby.start"));
    await vi.waitFor(() => expect(text()).toContain(t("error.server_error")));
    [away, shown.rounds] = [false, [round({ round: 82, problem: 7, problem_title: "Problem 7", matchup: "def_vs_bot", players: [agent("attack"), human("defence", "learner-one")] })]];
    await vi.advanceTimersByTimeAsync(REREAD_AFTER_MS);
    await vi.waitFor(() => expect([button(t("lobby.start"))?.disabled, Boolean(button(t("lobby.discard")))]).toEqual([false, true]));
  });

  it("is not passed over in silence when the problems cannot be read", async () => {
    openRange({ search: "?problem=7&matchup=def_vs_bot", answers: { "GET /api/problems/": () => refusal(500, "server_error") } });
    expect(await screen.findByText(t("error.server_error"))).toBeTruthy();
    expect([document.querySelectorAll(".tile").length, text().includes(t("matchup.pvp"))]).toEqual([0, false]);
  });

  it("counts the seconds from the press, and does not move a learner who left meanwhile", async () => {
    vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"] });
    const started = later<Response>();
    const { page } = making({ search: "?problem=7", answers: { [START]: () => started.answer } });
    fireEvent.click(await enabled(t("lobby.start")));
    await settled();
    act(() => { vi.advanceTimersByTime(3_000); });
    expect(button(t("lobby.starting_elapsed", { seconds: 3 }))?.disabled).toBe(true);
    history.replaceState(null, "", "/records");
    page.unmount();
    started.settle(json({ round: 82, phase: "running" }));
    await settled();
    expect(location.pathname).toBe("/records");
  });

  it.each<[string, typeof LEARNER, string, object[]]>([
    ["the problem asked for on the home page", LEARNER, "?problem=7", [problem(6), problem(7)]],
    ["the level of the round before", LEARNER, "?problem=7&matchup=def_vs_bot&step=3", [problem(7)]],
    ["what the learner chose when the range was last open", LEARNER, "", [problem(7)]],
    ["the draft that staff asked for, which the list leaves out", STAFF, "?problem=7", []],
  ])("opens with %s, and never with 1:1 first", async (name, me, search, listed) => {
    if (name.endsWith("last open")) {
      const { page } = openRange({ search: "?problem=7&matchup=def_vs_bot" });
      await screen.findByText("Situation of 7 <b>here</b>");
      page.unmount();
    }
    const problems = later<Response>();
    openRange({ me, search, answers: { "GET /api/problems/": () => problems.answer } });
    await screen.findByText(t("lobby.close"));
    expect([button(t("lobby.create_submit")), document.querySelector("h1")?.textContent?.trim()]).toEqual([undefined, ""]);
    problems.settle(json(listed));
    expect(await screen.findByText("Situation of 7 <b>here</b>")).toBeTruthy();
    expect(document.querySelector("h1")?.textContent).toBe("Problem 7");
    expect(new URLSearchParams(location.search).get("problem")).toBe("7");
    await vi.waitFor(() => expect(checked("step")).toBe(search.includes("step") ? "3" : "2"));
  });

  it.each(["", "?problem=7&matchup=def_vs_bot"])("offers the Agent level of the range's last round again, at the address %s", async (search) => {
    const players = [{ side: "attack", client: "bot", username: null, bot_name: "", step: "3", bot_run: null }, { side: "defence", client: "human", username: ME.username, bot_name: "", step: "", bot_run: null }];
    openRange({ search, range: { rounds: [round({ phase: "ended", problem: 7, matchup: "def_vs_bot", players })] } });
    await enabled(t("lobby.start"));
    expect(checked("step")).toBe("3");
  });

  it("is chosen among the wargame's own when nothing was asked for, and is the one last played on a range with rounds", async () => {
    const { page } = openRange({ answers: { "GET /api/problems/": () => json([problem(6), problem(7), problem(9, { wargame: "w2" })]) } });
    await screen.findByText("Problem 7");
    expect([...document.querySelectorAll(".tile-title")].map((title) => title.textContent)).toEqual(["Problem 6", "Problem 7"]);
    fireEvent.click(buttons(document.body, t("lobby.pick"))[1]!);
    expect(await screen.findByText("Situation of 7 <b>here</b>")).toBeTruthy();
    page.unmount();
    localStorage.clear();
    openRange({ range: { rounds: [round({ round: 80, phase: "ended", problem: 7, problem_title: "Problem 7", matchup: "def_vs_bot" })] } });
    expect(await enabled(t("lobby.start"))).toBeTruthy();
    expect(screen.getByText(t("round.see_result"))).toBeTruthy();
  });

  it.each([
    ["a problem defended against customers", "?problem=7", true, true],
    ["a problem defended where no customer is", "?problem=7", false, false],
    ["1:1", "?problem=7&matchup=pvp", true, true],
    ["a problem that the learner attacks", "?problem=6&matchup=atk_vs_bot", true, false],
  ])("states the objectives, and the mistake rule where a mistake is counted: %s", async (_name, search, customers, ruled) => {
    rememberWargames([{ id: "w1", customers, about: "About the site" }]);
    openRange({ search, range: { objectives: [{ key: "admin", name: "Admin account" }] } });
    expect(await screen.findByText("Admin account")).toBeTruthy();
    expect(Boolean(screen.queryByText(t("lobby.mistake_rule")))).toBe(ruled);
  });

  it.each<[string, string, boolean, boolean]>([
    ["a problem that leaves the engine mode alone", "?problem=7", false, true],
    ["a problem that sets it", "?problem=7", true, false],
    ["1:1 of a problem that sets it", "?problem=7&matchup=pvp", true, false],
    ["a problem that the learner attacks", "?problem=6&matchup=atk_vs_bot", false, false],
  ])("states the engine mode the WAF starts in to a person who defends it: %s", async (_name, search, sets, told) => {
    openRange({ search, answers: { "GET /api/problems/": () => json([problem(6), problem(7, { sets_rule_engine: sets })]) } });
    await enabled(t(search.endsWith("pvp") ? "lobby.create_submit" : "lobby.start"));
    expect(Boolean(screen.queryByText(t("lobby.engine_rule")))).toBe(told);
  });

  it("says that no problem is open when the range's wargame has none, for an address that names one too", async () => {
    openRange({ search: "?problem=7&matchup=pvp", answers: { "GET /api/problems/": () => json([problem(9, { wargame: "w2" })]) } });
    expect(await screen.findByText(t("lobby.no_problem"))).toBeTruthy();
    expect(button(t("lobby.create_submit"))).toBeUndefined();
  });

  it("shows the round that was made though its answer was lost, to be started from its row", async () => {
    const { shown } = making({ search: "?problem=7", answers: { "GET /api/problems/": () => json([problem(7)]), [CREATE]: () => { shown.rounds = [round({ round: 82, problem: 7 })]; throw new TypeError("network"); } } });
    fireEvent.click(await enabled(t("lobby.start")));
    await vi.waitFor(() => expect(buttons(document.body, t("lobby.discard"))).toHaveLength(1));
    expect(document.querySelector("tbody")?.textContent).toContain("82");
  });

  it("says that no problem is open once a start is refused because staff unpublished it", async () => {
    let listed: object[] = [problem(7)];
    making({ search: "?problem=7", answers: { "GET /api/problems/": () => json(listed), [CREATE]: () => { listed = []; return refusal(404, "unknown_problem"); } } });
    fireEvent.click(await enabled(t("lobby.start")));
    expect(await screen.findByText(t("lobby.no_problem"))).toBeTruthy();
    expect(button(t("lobby.start"))).toBeUndefined();
  });

  it("heads the objectives by the side the learner takes, against an Agent and in a 1:1", async () => {
    openRange({ search: "?problem=7", range: { objectives: [{ key: "admin", name: "Admin account" }] } });
    await enabled(t("lobby.start"));
    const headed = () => [t("lobby.objectives"), t("lobby.objectives.attacker")].map((title) => Boolean(screen.queryByText(title)));
    for (const [mode, seat, shown] of [["agent", "defence", [false, true]], ["agent", "attack", [true, false]], ["pvp", "attack", [true, false]], ["pvp", "defence", [false, true]]] as const) {
      choose("mode", mode);
      choose("seat", seat);
      await vi.waitFor(() => expect(headed()).toEqual(shown));
    }
  });

  it("cannot be started once an objective has fallen, and says why once", async () => {
    openRange({ search: "?problem=7", range: { objective_fallen: true, rounds: [round({ phase: "ended" })] } });
    expect((await screen.findByRole<HTMLButtonElement>("button", { name: t("lobby.start") })).disabled).toBe(true);
    expect(screen.getAllByText(t("error.objective_fallen"))).toHaveLength(1);
  });
});

describe("1:1 on its range", () => {
  it("is one press from an Agent and back, on the side the learner had", async () => {
    openRange({ search: "?problem=7&matchup=atk_vs_bot" });
    await enabled(t("lobby.start"));
    for (const [mode, matchup, label] of [["pvp", "pvp", "lobby.create_submit"], ["agent", "atk_vs_bot", "lobby.start"]] as const) {
      choose("mode", mode);
      await enabled(t(label));
      expect([new URLSearchParams(location.search).get("matchup"), checked("seat")]).toEqual([matchup, "attack"]);
    }
  });

  it("shows the wargame's name, address, text and mistake rule while a round of no problem runs", async () => {
    openRange({ range: { rounds: [round({ phase: "running" })], wargame_name: "Board", wargame_shown: { name: "Board", lead: "Django", about: "People post here.", host: "w1.example", customers: true } } });
    expect(await screen.findByText("w1 Board", { selector: "h1" })).toBeTruthy();
    for (const said of ["w1.example", "Django", "People post here.", t("lobby.mistake_rule")]) expect(text()).toContain(said);
  });

  it.each<[string, string, string, object]>([
    ["on the attack", "?problem=7&matchup=pvp", "attack", { matchup: "pvp", problem: 7, players: { attack: ME, defence: OPEN } }],
    ["on the defence", "?problem=7&matchup=pvp", "defence", { matchup: "pvp", problem: 7, players: { attack: OPEN, defence: ME } }],
    ["against the opponent of the round before", "?problem=7&matchup=pvp&attack=red-one&defence=learner-one", "defence", { matchup: "pvp", problem: 7, players: { attack: { username: "red-one" }, defence: ME } }],
    ["against that opponent, the sides changed", "?problem=7&matchup=pvp&attack=red-one&defence=learner-one", "attack", { matchup: "pvp", problem: 7, players: { attack: ME, defence: { username: "red-one" } } }],
  ])("asks for a side alone and makes the round that waits for the other: %s", async (_name, search, seat, body) => {
    const { called, posted } = making({ search });
    await enabled(t("lobby.create_submit"));
    expect(labelled("step")).toEqual([]);
    choose("seat", seat);
    fireEvent.click(await enabled(t("lobby.create_submit")));
    expect(await screen.findByText("82")).toBeTruthy();
    expect(posted).toEqual([body]);
    expect(called).not.toContain(START);
    expect(button(t("lobby.create_submit"))).toBeUndefined();
  });

  it("as a sandbox seats the learner on both sides and starts at once", async () => {
    const { posted } = making({ search: "?problem=7" });
    await enabled(t("lobby.start"));
    choose("mode", "sandbox");
    await vi.waitFor(() => expect([labelled("seat"), labelled("step")]).toEqual([[], []]));
    fireEvent.click(await enabled(t("lobby.start")));
    await vi.waitFor(() => expect(location.pathname).toBe("/rounds/82/attack"));
    expect(posted).toEqual([{ matchup: "sandbox", problem: 7, players: { attack: ME, defence: ME } }]);
  });

  it("says why it was not made, and can leave the seat of an opponent who plays elsewhere open", async () => {
    const refused = { path: "players.defence.username", code: "playing_elsewhere", params: { username: "red-one" } };
    const posted: unknown[] = [];
    openRange({ search: "?problem=7&matchup=pvp&attack=learner-one&defence=red-one", answers: { [CREATE]: (sent) => { posted.push(sent); return json({ errors: [refused] }, 409); } } });
    fireEvent.click(await enabled(t("lobby.create_submit")));
    expect(await screen.findByText(t("error.playing_elsewhere", { username: "red-one" }))).toBeTruthy();
    await press(t("lobby.player_kind.open"));
    fireEvent.click(await enabled(t("lobby.create_submit")));
    await vi.waitFor(() => expect(posted.at(-1)).toEqual({ matchup: "pvp", problem: 7, players: { attack: ME, defence: OPEN } }));
  });

  it("counts the seconds from the press, and stays off until the range shows the round", async () => {
    vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"] });
    const created = later<Response>();
    const { called, shown, given } = openRange({ search: "?problem=7&matchup=pvp", answers: { [CREATE]: () => created.answer } });
    const off = (seconds: number) => button(t("lobby.creating_elapsed", { seconds }))?.disabled;
    fireEvent.click(await enabled(t("lobby.create_submit")));
    await settled();
    expect(off(0)).toBe(true);
    act(() => { vi.advanceTimersByTime(3_000); });
    expect(off(3)).toBe(true);
    const reread = later<Response>();
    const reads = () => called.filter((call) => call === "GET /api/allocations/70/").length;
    const before = reads();
    given["GET /api/allocations/70/"] = () => reread.answer;
    created.settle(json({ round: 82, players: [], bot_tokens: {} }, 201));
    await settled();
    expect(reads()).toBe(before + 1);
    expect(off(3)).toBe(true);
    reread.settle(json({ ...shown, rounds: [round({ round: 82 })] }));
    expect(await screen.findByText("82")).toBeTruthy();
    expect(off(3)).toBeUndefined();
  });
});

describe("the settings by hand", () => {
  const seat = async (side: "attack" | "defence", username: string) => {
    const select = await screen.findByLabelText<HTMLSelectElement>(t(`col.${side}_player`));
    await vi.waitFor(() => expect([...select.options].map((option) => option.textContent)).toEqual([t("lobby.player_kind.open"), "blue-one", "learner-one", "red-one"]));
    fireEvent.change(select, { target: { value: username } });
  };
  const fold = () => screen.getByText(t("lobby.by_hand")).closest("details")!;
  const make = () => pressIn(fold(), t("lobby.create_submit"));

  it("are folded for staff and not there for a learner", async () => {
    const { page } = openRange({ me: STAFF, search: "?problem=7" });
    await enabled(t("lobby.start"));
    expect(fold().open).toBe(false);
    page.unmount();
    openRange({ search: "?problem=7" });
    await enabled(t("lobby.start"));
    expect(screen.queryByText(t("lobby.by_hand"))).toBeNull();
  });

  it.each<[string, string, () => unknown, object]>([
    ["both seats empty", "?problem=7&matchup=pvp", () => undefined, { matchup: "pvp", problem: 7, players: { attack: OPEN, defence: OPEN } }],
    ["any two players", "?problem=7&matchup=pvp", async () => { await seat("attack", "red-one"); await seat("defence", "blue-one"); }, { matchup: "pvp", problem: 7, players: { attack: { username: "red-one" }, defence: { username: "blue-one" } } }],
    ["one player on one side only", "?problem=7&matchup=pvp&attack=red-one", () => seat("defence", "red-one"), { matchup: "pvp", problem: 7, players: { attack: OPEN, defence: { username: "red-one" } } }],
    ["another matchup and a player", "?problem=7&matchup=pvp", async () => { choose("matchup", "atk_vs_bot"); await seat("attack", "red-one"); }, { matchup: "atk_vs_bot", problem: 7, players: { attack: { username: "red-one" }, defence: { bot: { step: "2" } } } }],
  ])("make a round with %s", async (_name, search, change, body) => {
    const { posted } = making({ me: STAFF, search });
    await enabled(t("lobby.create_submit"));
    await change();
    make();
    await vi.waitFor(() => expect(posted).toEqual([body]));
  });

  it("are open, and hold both players, when staff play again a round of two others", async () => {
    const { posted } = making({ me: STAFF, search: "?problem=7&matchup=pvp&attack=red-one&defence=blue-one" });
    await enabled(t("lobby.create_submit"));
    expect(fold().open).toBe(true);
    make();
    await vi.waitFor(() => expect(posted).toEqual([{ matchup: "pvp", problem: 7, players: { attack: { username: "red-one" }, defence: { username: "blue-one" } } }]));
  });

  it("name an Agent run from outside, whose token stands to copy beside the round that was made, not on another range", async () => {
    const copied = vi.fn(async () => undefined);
    vi.stubGlobal("navigator", { clipboard: { writeText: copied } });
    const outside = agent("attack", { step: "", bot_name: "outside-one" });
    const posted: unknown[] = [];
    const { shown, given, page } = openRange({
      me: STAFF, search: "?problem=7",
      answers: {
        [CREATE]: (body) => {
          posted.push(body);
          shown.rounds = [round({ round: 82, problem: 7, matchup: "def_vs_bot", players: [outside, human("defence", null)] })];
          return json({ round: 82, players: [outside], bot_tokens: { attack: "token-placeholder" } }, 201);
        },
      },
    });
    await enabled(t("lobby.start"));
    fireEvent.click(screen.getByLabelText(t("lobby.player_kind.driven")));
    type(screen.getByLabelText(t("lobby.bot_name")), "outside-one");
    make();
    expect(await screen.findByText("82")).toBeTruthy();
    expect(posted).toEqual([{ matchup: "def_vs_bot", problem: 7, players: { attack: { bot: { name: "outside-one" } }, defence: OPEN } }]);
    const [notice, ...more] = screen.getAllByText(t("lobby.token_once")).map((title) => title.closest(".notice"));
    expect(more).toEqual([]);
    expect(notice?.textContent).toContain("outside-one");
    expect(notice?.textContent).toContain("token-placeholder");
    await press(t("lobby.copy"));
    expect(await screen.findByText(t("lobby.copied"))).toBeTruthy();
    expect(copied).toHaveBeenCalledWith("token-placeholder");
    given["GET /api/allocations/71/"] = () => json({ allocation: 71, wargame: "w1", slot: 5, ready: true, objective_fallen: false, opened: "2026-01-01T00:00:00Z", expires_at: secondsFromNow(1_800), closed: null, closed_reason: "", ended_rounds: 0, objectives: [], rounds: [round({ round: 83 })] });
    page.rerender(<SignedIn {...STAFF}><RoundLobby params={{ allocation: "71" }} /></SignedIn>);
    expect(await screen.findByText("83")).toBeTruthy();
    expect(text()).not.toContain("token-placeholder");
  });
});
