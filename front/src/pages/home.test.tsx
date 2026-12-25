import { fireEvent, render, screen, within } from "@testing-library/preact";
import { describe, expect, it, vi } from "vitest";
import { ROUNDS_STREAM_PATH } from "../api/watch";
import { t, tFor } from "../strings";
import { sayOn } from "../testing/fakeEventSource";
import { human } from "../testing/round";
import { json, nothing, refusal, serve, type Answer } from "../testing/serve";
import { SignedIn } from "../testing/signedIn";
import { Home, HOME_PAST_RECORDS } from "./Home";
import { rangeAskKey, rememberRangeAsk } from "./rangeAsk";
import { RoundLobby } from "./RoundLobby";

const listed = (body: unknown) => () => json(body);
const range = (allocation: number, more = {}) => ({ allocation, wargame: "w1", slot: 1, ready: true, closed: null, ended_rounds: 0, objectives: [], rounds: [], ...more });
const problem = (id: number, more = {}) => ({ id, time_limit_s: null, wargame: "w1", side: "defence", title: `Problem ${id}`, summary: `Summary ${id}`, matchups: ["def_vs_bot"], bot_steps: ["1"], ...more });
const round = (id: number, more = {}) => ({ round: id, wargame: "w1", problem: null, problem_title: null, matchup: "pvp", phase: "running", ending: false, players: [], ...more });

function openHome(answers: Record<string, Answer> = {}) {
  const { called } = serve({ "GET /api/wargames/": listed([{ id: "w1", name: "First wargame", lead: "", about: "", host: "w1.example" }]), ...answers }, "", nothing);
  const show = () => render(<SignedIn user="learner-one"><Home params={{}} /></SignedIn>);
  return { called, page: show(), show };
}

const tile = async (title: string) => (await screen.findByText(title, { selector: ".tile-title" })).closest<HTMLElement>(".tile")!;
const openButton = async (title: string) => within(await tile(title)).getByText(t("home.open_range"));
const address = () => location.pathname + location.search;
const PROBLEMS = { "GET /api/problems/": listed([problem(3)]) };

describe("the problems on the home page", () => {
  it("are 1:1 and every problem against an Agent, each with its title and matchup only, in the design the user had back on 2026-12-03", async () => {
    const { page } = openHome({ "GET /api/problems/": listed([problem(3, { matchups: ["def_vs_bot", "atk_vs_bot"] })]) });
    await tile("Problem 3");
    expect([...document.querySelectorAll(".tile-body")].map((body) => [...body.children].map((part) => part.textContent))).toEqual([
      [t("matchup.pvp"), t("home.open_range")],
      [`${t("matchup.def_vs_bot")}, ${t("matchup.atk_vs_bot")}`, "Problem 3", t("home.open_range")],
    ]);
    expect(document.querySelector(".target-head")?.textContent).toBe(`${t("home.target")}w1 First wargamew1.example`);
    for (const drawn of [".topnav-brand svg", ".hero-art", ".tile-band", ".tile-icon"]) expect(page.container.querySelector(drawn), drawn).not.toBeNull();
  });

  it.each([
    ["the tile", () => tile("Problem 3")],
    ["its button", () => openButton("Problem 3")],
  ])("open the range for the problem on a click on %s", async (_name, target) => {
    openHome({ ...PROBLEMS, "POST /api/allocations/": () => json(range(626), 201) });
    fireEvent.click(await target());
    await vi.waitFor(() => expect(address()).toBe("/allocations/626?problem=3&matchup=def_vs_bot"));
  });
});

describe("opening a range", () => {
  it.each([
    ["1:1", t("matchup.pvp"), "w1 First wargame", "seat"],
    ["a problem", "Problem 3", "Problem 3", "step"],
  ])("shows the page of %s that was pressed, also in a held range whose last round was another matchup", async (_name, pressed, title, asked) => {
    const attacked = problem(4, { side: "attack", matchups: ["atk_vs_bot"] });
    const holding = range(625, { expires_at: "2099-01-01T00:00:00Z", rounds: [round(81, { phase: "ended", matchup: "atk_vs_bot", problem: 4 })] });
    const { page } = openHome({
      "GET /api/problems/": listed([problem(3), attacked]),
      "POST /api/allocations/": () => json(holding, 201),
      "GET /api/allocations/625/": listed(holding),
      "GET /api/bot-steps/": listed([{ id: "1", attack: { pace: { window_s: 60, per_window: 1 } }, defence: { pace: { window_s: 60, per_window: 1 } } }]),
    });
    fireEvent.click(await openButton(pressed));
    await vi.waitFor(() => expect(location.pathname).toBe("/allocations/625"));
    page.unmount();
    render(<SignedIn user="learner-one"><RoundLobby params={{ allocation: "625" }} /></SignedIn>);
    await vi.waitFor(() => expect([document.querySelector("h1")?.textContent, Boolean(document.querySelector(`input[name=${asked}]`))]).toEqual([title, true]));
  });

  function held() {
    let answer: () => void = () => undefined;
    const open = () => new Promise<Response>((resolve) => { answer = () => resolve(json(range(888), 201)); });
    return { ...openHome({ "POST /api/allocations/": open }), answer: () => answer() };
  }

  it("asks for one range however often it is pressed, also from the page shown again, and moves to it once it is there", async () => {
    const { called, page, show, answer } = held();
    fireEvent.click(await openButton(t("matchup.pvp")));
    fireEvent.click(await tile(t("matchup.pvp")));
    page.unmount();
    show();
    fireEvent.click(await openButton(t("matchup.pvp")));
    answer();
    await vi.waitFor(() => expect(address()).toBe("/allocations/888?matchup=pvp"));
    expect(called.filter((call) => call.startsWith("POST"))).toEqual(["POST /api/allocations/"]);
  });

  it("is dropped when the learner goes to another page meanwhile", async () => {
    const { page, answer } = held();
    fireEvent.click(await openButton(t("matchup.pvp")));
    history.replaceState(null, "", "/records");
    page.unmount();
    answer();
    await new Promise((resolve) => setTimeout(resolve, 10));
    expect(address()).toBe("/records");
  });

  it("says that every range is taken and asks for nothing more", async () => {
    const { called } = openHome({ "POST /api/allocations/": () => refusal(503, "range_quota_full") });
    fireEvent.click(await openButton(t("matchup.pvp")));
    expect(await screen.findByText(t("error.range_quota_full"))).toBeTruthy();
    expect(called.at(-1)).toBe("POST /api/allocations/");
  });

  it("moves to the range the platform made for the problem though the answer was lost", async () => {
    const { called } = openHome({
      ...PROBLEMS,
      "POST /api/allocations/": () => new Response("<html>502 Bad Gateway</html>", { status: 502, headers: { "Content-Type": "text/html" } }),
      "GET /api/allocations/": (): Response => json(called.includes("POST /api/allocations/") ? [range(889)] : []),
    });
    fireEvent.click(await openButton("Problem 3"));
    await vi.waitFor(() => expect(address()).toBe("/allocations/889?problem=3&matchup=def_vs_bot"));
  });

  it.each([
    ["with no round under way", [], ""],
    ["with a round running, which it says", [round(12)], ` ${t("lobby.close_warning_running", { round: 12 })}`],
  ])("returns the range the learner holds and opens the one they pressed by one confirm button: %s", async (_name, rounds, warned) => {
    let holds = true;
    const { called } = openHome({
      ...PROBLEMS,
      "GET /api/allocations/": () => json(holds ? [range(957, { wargame: "w2", rounds })] : []),
      "POST /api/allocations/": () => (holds ? refusal(409, "range_held", "", { allocation: 957 }) : json(range(958), 201)),
      "POST /api/allocations/957/close/": () => {
        holds = false;
        return json({ closed: "2026-01-01T00:00:00Z" });
      },
    });
    await screen.findByText(t("home.held_range.back"));
    fireEvent.click(await openButton("Problem 3"));
    const confirm = await screen.findByText(t("home.range_held.return"));
    expect(confirm.closest(".notice")?.textContent).toBe(`${t("home.range_held", { wargame: "w2" })}${warned}${t("home.range_held.return")}`);
    expect(called).not.toContain("POST /api/allocations/957/close/");
    fireEvent.click(confirm);
    await vi.waitFor(() => expect(address()).toBe("/allocations/958?problem=3&matchup=def_vs_bot"));
    expect(called.filter((call) => call.startsWith("POST"))).toEqual(["POST /api/allocations/", "POST /api/allocations/957/close/", "POST /api/allocations/"]);
  });

  it("says it is opening the range once the answer has taken 2 seconds", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval", "Date"] });
    openHome({ "POST /api/allocations/": () => new Promise<Response>(() => undefined) });
    await vi.waitFor(() => expect(document.querySelector(".tile")).toBeTruthy());
    fireEvent.click(await openButton(t("matchup.pvp")));
    await vi.advanceTimersByTimeAsync(1_000);
    expect(screen.queryByText(/range 여는 중/)).toBeNull();
    await vi.advanceTimersByTimeAsync(2_000);
    expect(screen.getByText(t("home.range_opening", { seconds: 3 }))).toBeTruthy();
  });

  it("waits, and says so, while the number the learner gave back is not free yet, and opens the range once it is", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    let free = false;
    const { called } = openHome({ "POST /api/allocations/": () => (free ? json(range(959), 201) : refusal(503, "range_not_free_yet", "", { retry_after: 5 })) });
    await vi.waitFor(() => expect(document.querySelector(".tile")).toBeTruthy());
    fireEvent.click(await openButton(t("matchup.pvp")));
    expect(await screen.findByText(t("home.range_wait", { seconds: 0 }))).toBeTruthy();
    expect(location.pathname).toBe("/");
    free = true;
    await vi.advanceTimersByTimeAsync(5_000);
    await vi.waitFor(() => expect(address()).toBe("/allocations/959?matchup=pvp"));
    expect(called.filter((call) => call.startsWith("POST"))).toEqual(["POST /api/allocations/", "POST /api/allocations/"]);
  });
});

describe("the player's own ranges and rounds", () => {
  it.each([
    ["with no round, opened for a problem", {}, (): void => rememberRangeAsk(625, { problem: 17 }), t("home.held_range"), "/allocations/625?problem=17"],
    ["whose rounds ended", { ended_rounds: 2 }, (): void => undefined, t("home.held_range.ended", { count: 2 }), "/allocations/625"],
    ["with a round still running", { rounds: [round(12)] }, (): void => localStorage.setItem(rangeAskKey(625), "{not json"), "", "/allocations/625"],
  ])("lead back to a range %s", async (_name, more, remember, line, href) => {
    remember();
    openHome({ "GET /api/allocations/": listed([range(625, more)]) });
    const back = (await screen.findByText(t("home.held_range.back"))).closest("a")!;
    expect(back.getAttribute("href")).toBe(href);
    expect(back.closest(".list-row")?.querySelector(".list-row-main")?.textContent).toBe(`w1 First wargame${line}`);
  });

  it("name the round and link the seat the player holds, never the opponent's", async () => {
    openHome({ "GET /api/rounds/?mine=true": listed([round(9, { players: [human("attack", "operator"), human("defence", "learner-one")] })]) });
    const row = (await screen.findByText(t("round.name", { round: 9 }))).closest<HTMLElement>(".list-row")!;
    expect(row.querySelector(".list-row-main")?.textContent).toContain(tFor("matchup", "pvp"));
    expect([...row.querySelectorAll(".list-row-side a")].map((link) => link.getAttribute("href"))).toEqual(["/rounds/9/defence"]);
  });
});

describe("a home page left open", () => {
  it("shows the round and the open seat that came meanwhile, each time the platform says the rounds changed", async () => {
    const lists: Record<string, object[]> = { "?mine=true": [], "?state=joinable": [] };
    const { called } = openHome(Object.fromEntries(Object.keys(lists).map((query) => [`GET /api/rounds/${query}`, () => json(lists[query])])));
    await vi.waitFor(() => expect(called).toContain("GET /api/allocations/"));
    expect(screen.queryByText(t("home.my_players"))).toBeNull();
    lists["?state=joinable"] = [round(14, { phase: "created", players: [human("attack", "rival"), human("defence", null)] })];
    sayOn(ROUNDS_STREAM_PATH, { settled: false });
    expect(await screen.findByText(t("home.join_side", { side: t("side.defence"), ro: "로" }))).toBeTruthy();
    lists["?mine=true"] = [round(15, { players: [human("attack", "rival"), human("defence", "learner-one")] })];
    sayOn(ROUNDS_STREAM_PATH, { settled: false });
    expect(await screen.findByText(t("page.defence"))).toBeTruthy();
  });
});

describe("rounds another player opened", () => {
  it("are listed latest first with their empty seat only, and taking the seat opens its console", async () => {
    const { called } = openHome({
      "GET /api/rounds/?mine=true": listed([round(9)]),
      "GET /api/rounds/?state=joinable": listed([9, 11, 12].map((id) => round(id, { phase: "created", players: [human("attack", null), human("defence", "rival")] }))),
      "POST /api/rounds/12/players/attack/join/": () => json(human("attack", "learner-one")),
    });
    const seats = await screen.findAllByText(t("home.join_side", { side: t("side.attack"), ro: "으로" }));
    expect(seats.map((button) => button.closest(".list-row")?.querySelector(".list-row-id")?.textContent)).toEqual([12, 11].map((id) => t("round.name", { round: id })));
    expect(screen.queryByText(t("home.join_side", { side: t("side.defence"), ro: "로" }))).toBeNull();
    fireEvent.click(seats[0]!);
    await vi.waitFor(() => expect(address()).toBe("/rounds/12/attack"));
    expect(called).toContain("POST /api/rounds/12/players/attack/join/");
  });
});

describe("past rounds", () => {
  it("are the latest records, newest round first, each with a link to its record", async () => {
    const record = (round_number: number) => ({ record: round_number + 100, round_number, wargame: "w1", problem: null, problem_title: null, matchup: "pvp", steps: {}, ended: "2026-01-01T00:00:00Z", end_reason: "time_limit", incomplete: false });
    const { called } = openHome({ [`GET /api/records/?limit=${HOME_PAST_RECORDS}`]: listed([record(3), record(5), record(4)]) });
    const links = await screen.findAllByText(t("records.open"));
    expect(links.map((link) => link.closest("a")?.getAttribute("href"))).toEqual(["/records/105", "/records/104", "/records/103"]);
    expect(called).toContain(`GET /api/records/?limit=${HOME_PAST_RECORDS}`);
  });
});
