import { fireEvent, render, screen, within } from "@testing-library/preact";
import { describe, expect, it, vi } from "vitest";
import { SessionContext } from "../api/hooks";
import { t, tFor } from "../strings";
import { Home, HOME_PAST_RECORDS } from "./Home";
import { rangeAskKey, rememberRangeAsk } from "./rangeAsk";

type Answers = Record<string, (signal?: AbortSignal | null) => Response | Promise<Response>>;

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

const listed = (body: unknown) => () => json(200, body);
const refusal = (status: number, code: string, params = {}) => json(status, { errors: [{ path: "", code, params }] });
const range = (allocation: number, more = {}) => ({ allocation, wargame: "w1", slot: 1, ready: true, closed: null, ended_rounds: 0, rounds: [], ...more });
const problem = (id: number, more = {}) => ({ id, wargame: "w1", side: "defence", title: `Problem ${id}`, summary: `Summary ${id}`, matchups: ["def_vs_bot"], bot_steps: ["1"], ...more });
const seat = (side: string, username: string | null) => ({ side, client: "human", username, bot_name: "", step: "", bot_run: null, left_of_round_s: null });
const round = (id: number, more = {}) => ({ round: id, wargame: "w1", problem: null, problem_title: null, matchup: "pvp", phase: "running", ending: false, players: [], ...more });

function openHome(answers: Answers = {}) {
  document.cookie = "cr_csrf=token";
  const calls: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const call = `${init?.method ?? "GET"} ${String(input)}`;
    calls.push(call);
    return answers[call]?.(init?.signal) ?? json(200, call === "GET /api/wargames/" ? [{ id: "w1", name: "First wargame", lead: "", about: "", host: "w1.example" }] : []);
  }));
  const me = { user: "learner-one", is_staff: false, must_change_password: false, approved: true };
  const show = () => render(
    <SessionContext.Provider value={{ me, loading: false, reload: () => undefined, signedIn: () => undefined }}>
      <Home params={{}} />
    </SessionContext.Provider>,
  );
  return { calls, page: show(), show };
}

const tile = async (title: string) => (await screen.findByText(title, { selector: ".tile-title" })).closest<HTMLElement>(".tile")!;
const openButton = async (title: string) => within(await tile(title)).getByText(t("home.open_range"));
const address = () => location.pathname + location.search;
const PROBLEMS = { "GET /api/problems/": listed([problem(3)]) };

describe("the problems on the home page", () => {
  it("are 1:1 and every problem against an Agent, each with its title and matchup only, in the design the user had back on 2026-12-03", async () => {
    const { page } = openHome({ "GET /api/problems/": listed([problem(3, { matchups: ["def_vs_bot", "atk_vs_bot"] }), problem(4, { matchups: ["pvp"] })]) });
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
    openHome({ ...PROBLEMS, "POST /api/allocations/": () => json(201, range(626)) });
    fireEvent.click(await target());
    await vi.waitFor(() => expect(address()).toBe("/allocations/626?problem=3"));
  });
});

describe("opening a range", () => {
  function held() {
    let answer: () => void = () => undefined;
    const open = (signal?: AbortSignal | null) => new Promise<Response>((resolve, reject) => {
      answer = () => resolve(json(201, range(888)));
      signal?.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")));
    });
    return { ...openHome({ "POST /api/allocations/": open }), answer: () => answer() };
  }

  it("asks for one range however often it is pressed, also from the page shown again, and moves to it once it is there", async () => {
    const { calls, page, show, answer } = held();
    fireEvent.click(await openButton(t("matchup.pvp")));
    fireEvent.click(await tile(t("matchup.pvp")));
    page.unmount();
    show();
    fireEvent.click(await openButton(t("matchup.pvp")));
    answer();
    await vi.waitFor(() => expect(address()).toBe("/allocations/888"));
    expect(calls.filter((call) => call.startsWith("POST"))).toEqual(["POST /api/allocations/"]);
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
    const { calls } = openHome({ "POST /api/allocations/": () => refusal(503, "range_quota_full") });
    fireEvent.click(await openButton(t("matchup.pvp")));
    expect(await screen.findByText(t("error.range_quota_full"))).toBeTruthy();
    expect(calls.at(-1)).toBe("POST /api/allocations/");
  });

  it("moves to the range the platform made for the problem though the answer was lost", async () => {
    const { calls } = openHome({
      ...PROBLEMS,
      "POST /api/allocations/": () => new Response("<html>502 Bad Gateway</html>", { status: 502, headers: { "Content-Type": "text/html" } }),
      "GET /api/allocations/": (): Response => json(200, calls.includes("POST /api/allocations/") ? [range(889)] : []),
    });
    fireEvent.click(await openButton("Problem 3"));
    await vi.waitFor(() => expect(address()).toBe("/allocations/889?problem=3"));
  });

  it("points a learner who holds a range already to that range", async () => {
    openHome({ "POST /api/allocations/": () => refusal(409, "range_held", { allocation: 957 }) });
    fireEvent.click(await openButton(t("matchup.pvp")));
    expect((await screen.findByText(t("home.range_held.go"))).closest("a")?.getAttribute("href")).toBe("/allocations/957");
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
    openHome({ "GET /api/rounds/?mine=true": listed([round(9, { players: [seat("attack", "operator"), seat("defence", "learner-one")] })]) });
    const row = (await screen.findByText(t("round.name", { round: 9 }))).closest<HTMLElement>(".list-row")!;
    expect(row.querySelector(".list-row-main")?.textContent).toContain(tFor("matchup", "pvp"));
    expect([...row.querySelectorAll(".list-row-side a")].map((link) => link.getAttribute("href"))).toEqual(["/rounds/9/defence"]);
  });
});

describe("rounds another player opened", () => {
  it("are listed latest first with their empty seat only, and taking the seat opens its console", async () => {
    const { calls } = openHome({
      "GET /api/rounds/?mine=true": listed([round(9)]),
      "GET /api/rounds/?state=joinable": listed([9, 11, 12].map((id) => round(id, { phase: "created", players: [seat("attack", null), seat("defence", "rival")] }))),
      "POST /api/rounds/12/players/attack/join/": () => json(200, seat("attack", "learner-one")),
    });
    const seats = await screen.findAllByText(t("home.join_side", { side: t("side.attack"), ro: "으로" }));
    expect(seats.map((button) => button.closest(".list-row")?.querySelector(".list-row-id")?.textContent)).toEqual([12, 11].map((id) => t("round.name", { round: id })));
    expect(screen.queryByText(t("home.join_side", { side: t("side.defence"), ro: "로" }))).toBeNull();
    fireEvent.click(seats[0]!);
    await vi.waitFor(() => expect(address()).toBe("/rounds/12/attack"));
    expect(calls).toContain("POST /api/rounds/12/players/attack/join/");
  });
});

describe("past rounds", () => {
  it("are the latest records, newest round first, each with a link to its record", async () => {
    const record = (round_number: number) => ({ record: round_number + 100, round_number, wargame: "w1", problem: null, problem_title: null, matchup: "pvp", steps: {}, ended: "2026-01-01T00:00:00Z", end_reason: "time_limit", incomplete: false });
    const { calls } = openHome({ [`GET /api/records/?limit=${HOME_PAST_RECORDS}`]: listed([record(3), record(5), record(4)]) });
    const links = await screen.findAllByText(t("records.open"));
    expect(links.map((link) => link.closest("a")?.getAttribute("href"))).toEqual(["/records/105", "/records/104", "/records/103"]);
    expect(calls).toContain(`GET /api/records/?limit=${HOME_PAST_RECORDS}`);
  });
});
