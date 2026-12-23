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
import { RoundLobby } from "./RoundLobby";

const LEARNER = { user: "learner-one", staff: false };
const STAFF = { user: "admin", staff: true };

const agent = (side: string, more = {}) => ({ side, client: "bot", username: null, bot_name: "", step: "2", bot_run: "running", left_of_round_s: null, ...more });
const MINE = [human("attack", "rival"), human("defence", "learner-one")];
const round = (more = {}) => ({ round: 81, wargame: "w1", problem: null, problem_title: null, matchup: "pvp", phase: "created", ending: false, starting_since: null, players: MINE, ...more });
const problem = (id: number, more = {}) => ({ id, wargame: "w1", side: "defence", title: `Problem ${id}`, summary: "", matchups: ["def_vs_bot"], bot_steps: ["2", "3"], sets_rule_engine: false, ...more });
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
    "GET /api/problems/": () => json([problem(6, { side: "attack", matchups: ["atk_vs_bot"] }), problem(7)]),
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
    const { shown } = openRange({ range: { ready: false } });
    expect(await screen.findByText(t("lobby.preparing_elapsed", { elapsed: "03:12" }))).toBeTruthy();
    expect(button(t("lobby.create_submit"))?.disabled).toBe(true);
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

  it("says that it could not be built, and is held no more", async () => {
    const { called } = openRange({ range: { ready: false, closed: "2026-01-01T00:05:00Z", closed_reason: "range_build_failed" } });
    expect(await screen.findByText(t("lobby.build_failed"))).toBeTruthy();
    expect(called).not.toContain("POST /api/allocations/70/heartbeat/");
  });

  it.each([["staff", STAFF, true], ["a learner", LEARNER, false]])("is named by its slot number to staff only: %s", async (_who, me, named) => {
    openRange({ me });
    await screen.findByText(t("lobby.create"));
    expect(text().includes(t("slot.name", { slot: 4 }))).toBe(named);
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

describe("the form that makes a round", () => {
  const CREATE = "POST /api/allocations/70/rounds/";
  const createButton = async () => {
    await vi.waitFor(() => expect(button(t("lobby.create_submit"))?.disabled).toBe(false));
    return button(t("lobby.create_submit"))!;
  };
  const chosenMatchup = () => document.querySelector<HTMLInputElement>("input[name=matchup]:checked")?.value;
  const levels = () => [...document.querySelectorAll<HTMLInputElement>("input[name=step-attack]")];

  async function seat(side: "attack" | "defence", username: string) {
    const select = screen.getByLabelText<HTMLSelectElement>(t(`col.${side}_player`));
    await vi.waitFor(() => expect([...select.options].map((option) => option.textContent)).toEqual([t("lobby.player_kind.open"), "blue-one", "learner-one", "red-one"]));
    fireEvent.change(select, { target: { value: username } });
  }

  const ME = { username: "learner-one" };
  const OPEN = { open: true };
  it.each<[string, typeof LEARNER, string, () => unknown, object]>([
    ["with both seats empty for staff", STAFF, "", () => undefined, { matchup: "pvp", players: { attack: OPEN, defence: OPEN } }],
    ["with the learner on the attack and an empty seat", LEARNER, "", () => undefined, { matchup: "pvp", players: { attack: ME, defence: OPEN } }],
    ["with the opponent the learner picks", LEARNER, "", () => seat("defence", "red-one"), { matchup: "pvp", players: { attack: ME, defence: { username: "red-one" } } }],
    ["with the learner in one seat only when they move to the other", LEARNER, "", () => seat("defence", "learner-one"), { matchup: "pvp", players: { attack: OPEN, defence: ME } }],
    ["with the players of the round before", STAFF, "?matchup=pvp&attack=red-one&defence=blue-one", () => undefined, { matchup: "pvp", players: { attack: { username: "red-one" }, defence: { username: "blue-one" } } }],
    ["with the learner in both seats of a sandbox", LEARNER, "", () => fireEvent.click(screen.getByLabelText(t("matchup.sandbox"))), { matchup: "sandbox", players: { attack: ME, defence: ME } }],
    ["with the problem, the level picked and nobody else in the learner's seat", LEARNER, "?problem=7&defence=red-one", () => fireEvent.click(levels()[1]!), { matchup: "def_vs_bot", problem: 7, players: { attack: { bot: { step: "3" } }, defence: ME } }],
  ])("sends the round %s", async (_name, me, search, change, body) => {
    const posted: unknown[] = [];
    openRange({
      me, search,
      answers: {
        [CREATE]: (sent) => {
          posted.push(sent);
          return json({ round: 82, players: [], bot_tokens: {} }, 201);
        },
      },
    });
    await createButton();
    await change();
    fireEvent.click(await createButton());
    await vi.waitFor(() => expect(posted).toEqual([body]));
  });

  it.each<[string, typeof LEARNER, string, object[]]>([
    ["the problem asked for on the home page", LEARNER, "?problem=7", [problem(6, { side: "attack", matchups: ["atk_vs_bot"] }), problem(7)]],
    ["the matchup and the level of the round before", LEARNER, "?problem=7&matchup=def_vs_bot&step=3", [problem(7, { side: "attack", matchups: ["atk_vs_bot", "def_vs_bot"] })]],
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
    await screen.findByText("w1", { selector: "h1" });
    expect(chosenMatchup()).toBeUndefined();
    problems.settle(json(listed));
    expect(await screen.findByText("Situation of 7 <b>here</b>")).toBeTruthy();
    expect(chosenMatchup()).toBe("def_vs_bot");
    expect(new URLSearchParams(location.search).get("problem")).toBe("7");
    await vi.waitFor(() => expect(levels().find((level) => level.checked)?.value).toBe(search.includes("step") ? "3" : "2"));
  });

  it.each([["def_vs_bot", 1], ["sandbox", 2]] as const)("names the learner on each seat of %s that nobody else can take", async (matchup, seats) => {
    openRange({ search: `?problem=7&matchup=${matchup}` });
    await createButton();
    expect(screen.getAllByText("learner-one", { selector: "form *", ignore: "option" })).toHaveLength(seats);
  });

  it("offers the levels that the problem allows, each with the Agent's pace", async () => {
    openRange({ search: "?problem=7" });
    await vi.waitFor(() => expect(levels().map((level) => level.closest("label")?.textContent)).toEqual(["2", "3"].map((id) =>
      tFor("bot_step", id) + t("lobby.step_pace.attack", { minutes: 1, count: id }))));
  });

  it.each([
    ["a problem defended against customers", "?problem=7", true, true],
    ["a problem defended where no customer is", "?problem=7", false, false],
    ["1:1", "", true, true],
    ["a problem that the learner attacks", "?problem=6", true, false],
  ])("states the objectives, and the mistake rule where a mistake is counted: %s", async (_name, search, customers, ruled) => {
    rememberWargames([{ id: "w1", customers, about: "About the site" }]);
    openRange({ search, range: { objectives: [{ key: "admin", name: "Admin account" }] } });
    expect(await screen.findByText("Admin account")).toBeTruthy();
    expect(Boolean(screen.queryByText(t("lobby.mistake_rule")))).toBe(ruled);
    expect(Boolean(screen.queryByText("About the site"))).toBe(search === "");
  });

  it.each<[string, string, boolean, boolean]>([
    ["a problem that leaves the engine mode alone", "?problem=7", false, true],
    ["a problem that sets it", "?problem=7", true, false],
    ["1:1, which no problem sets up", "", true, true],
    ["a problem that the learner attacks", "?problem=6", false, false],
  ])("states the engine mode the WAF starts in to a person who defends it: %s", async (_name, search, sets, told) => {
    openRange({ search, answers: { "GET /api/problems/": () => json([problem(6, { side: "attack", matchups: ["atk_vs_bot"] }), problem(7, { sets_rule_engine: sets })]) } });
    await createButton();
    expect(Boolean(screen.queryByText(t("lobby.engine_rule")))).toBe(told);
  });

  it("counts the seconds from the press, and stays off until the range shows the round", async () => {
    vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"] });
    const created = later<Response>();
    const { called, shown, given } = openRange({ answers: { [CREATE]: () => created.answer } });
    const off = (seconds: number) => button(t("lobby.creating_elapsed", { seconds }))?.disabled;
    fireEvent.click(await createButton());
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

  it("says under the seat why the round was not made", async () => {
    const refused = { path: "players.defence.username", code: "playing_elsewhere", params: { username: "red-one" } };
    openRange({ search: "?matchup=pvp&defence=red-one", answers: { [CREATE]: () => json({ errors: [refused] }, 409) } });
    fireEvent.click(await createButton());
    expect(await screen.findByText(t("error.playing_elsewhere", { username: "red-one" }))).toBeTruthy();
  });

  it("is off once an objective has fallen, and says why once", async () => {
    openRange({ range: { objective_fallen: true, rounds: [round({ phase: "ended" })] } });
    expect((await screen.findByRole<HTMLButtonElement>("button", { name: t("lobby.create_submit") })).disabled).toBe(true);
    expect(screen.getAllByText(t("error.objective_fallen"))).toHaveLength(1);
  });

  describe("for an Agent run from outside", () => {
    async function made(me: typeof LEARNER, choose: () => unknown = () => undefined) {
      const posted: unknown[] = [];
      const { shown, given, page } = openRange({
        me, search: "?problem=7",
        answers: {
          [CREATE]: (body) => {
            posted.push(body);
            shown.rounds = [round({ round: 82, matchup: "def_vs_bot", players: [agent("attack", { step: "", bot_name: "outside-one" }), human("defence", null)] })];
            return json({ round: 82, players: [agent("attack", { step: "", bot_name: "outside-one" })], bot_tokens: { attack: "token-placeholder" } }, 201);
          },
        },
      });
      await createButton();
      choose();
      fireEvent.click(await createButton());
      expect(await screen.findByText("82")).toBeTruthy();
      expect(button(t("lobby.create_submit"))).toBeUndefined();
      return { posted, given, page };
    }

    it("lets staff name it, and shows them its token to copy beside the round that was made, not on another range", async () => {
      const copied = vi.fn(async () => undefined);
      vi.stubGlobal("navigator", { clipboard: { writeText: copied } });
      const { posted, given, page } = await made(STAFF, () => {
        fireEvent.click(screen.getByLabelText(t("lobby.player_kind.driven")));
        type(screen.getByLabelText(t("lobby.bot_name")), "outside-one");
      });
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

    it("offers a learner neither the choice nor a token", async () => {
      await made(LEARNER, () => expect(screen.queryByText(t("lobby.player_kind.driven"))).toBeNull());
      expect(text()).not.toContain("token-placeholder");
    });
  });
});
