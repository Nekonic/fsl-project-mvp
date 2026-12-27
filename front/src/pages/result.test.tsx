import { act, fireEvent, render, screen } from "@testing-library/preact";
import { describe, expect, it, vi } from "vitest";
import { App, SIGNED_IN_KEY } from "../App";
import { score } from "../../mock/fixtures/result";
import { ScoreReport } from "../panes/Score";
import { rememberAllocation, rememberEndReason, rememberRound, rememberScore } from "../roundMemory";
import { t } from "../strings";
import { sayOn, sendToRound } from "../testing/fakeEventSource";
import { human } from "../testing/round";
import { json, nothing, refusal, serve, type Answer } from "../testing/serve";
import { SignedIn } from "../testing/signedIn";
import { Result } from "./Result";

const ROUND = 95;

const never = () => new Promise<Response>(() => undefined);
const round = (more = {}) => ({
  round: ROUND, allocation: 9, wargame: "w1", problem: null, matchup: "pvp", phase: "ended", ending: false, players: [human("attack", "red-one"), human("defence", "blue-one")],
  started: "2026-01-01T00:00:00Z", ends_at: null, ended: "2026-01-01T00:10:00Z", end_reason: "time_limit", ended_by: "", ended_by_role: "", operated: true, opened_by: "red-one", judge_at: null, ...more,
});
const range = (more = {}) => ({ allocation: 9, wargame: "w1", slot: 1, ready: true, objective_fallen: false, expires_at: "2099-01-01T00:30:00Z", closed: null, ended_rounds: 1, rounds: [], ...more });
const pending = { ...score, pending: true };
const running = () => refusal(409, "round_running");

const served = (answers: Record<string, Answer>) => serve({
  [`GET /api/rounds/${ROUND}/`]: () => json(round()),
  [`GET /api/rounds/${ROUND}/score/`]: () => json(score),
  "GET /api/allocations/9/": () => json(range()),
  ...answers,
}, "", nothing).called;

function openResult(answers: Record<string, Answer> = {}, user = "blue-one", search = "") {
  history.replaceState(null, "", `/rounds/${ROUND}/result${search}`);
  const calls = served(answers);
  render(<SignedIn user={user}><Result params={{ round: String(ROUND) }} /></SignedIn>);
  return calls;
}

const head = () => document.querySelector(".hero")?.textContent;
const link = (label: string) => screen.queryByText(label)?.closest("a")?.getAttribute("href");

describe("the result page", () => {
  it("shows nothing of the round until the round and its score are read, then all but what the range's read decides", async () => {
    let answer: (response: Response) => void = () => undefined;
    openResult({
      [`GET /api/rounds/${ROUND}/score/`]: () => new Promise((resolve) => { answer = resolve; }),
      "GET /api/allocations/9/": never,
    });
    expect(await screen.findByText(t("common.loading"))).toBeTruthy();
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(head()).toBeUndefined();
    answer(json(score));
    expect(await screen.findByText("Accounts, partial")).toBeTruthy();
    expect(head()).toContain(t("end_reason.time_limit"));
    expect(screen.queryByText(t("common.loading"))).toBeNull();
    expect(screen.queryByText(t("result.next_round"))).toBeNull();
  });

  it("is whole at its first paint right after a forfeit, from what the console knew", () => {
    rememberRound(round({ phase: "running", ended: null, end_reason: "" }) as never);
    rememberAllocation(range() as never);
    rememberEndReason(ROUND, "forfeit_attack");
    rememberScore(ROUND, pending as never);
    openResult({ [`GET /api/rounds/${ROUND}/`]: never, [`GET /api/rounds/${ROUND}/score/`]: never, "GET /api/allocations/9/": never });
    expect(head()).toContain(t("end_reason.forfeit_attack"));
    expect(screen.getByText(t("result.next_round"))).toBeTruthy();
    expect(screen.getByText(t("score.pending"))).toBeTruthy();
    expect(screen.getByText("Accounts, partial")).toBeTruthy();
    expect(screen.getByText("5.188.10.10")).toBeTruthy();
  });

  it.each([
    ["the attacker's", "red-one", "", "attack", never],
    ["the defender's", "blue-one", "", "defence", running],
    ["the asked", "admin", "?side=attack", "attack", running],
  ])("lists the objectives from %s side, the fallen first, while the score is not there yet", async (_whose, user, search, side, answer) => {
    openResult({
      [`GET /api/rounds/${ROUND}/score/`]: answer,
      [`GET /api/rounds/${ROUND}/${side}/state/`]: () => json({ objectives: [{ key: "a", name: "Kept one", state: "kept" }, { key: "b", name: "Fallen one", state: "lost" }] }),
    }, user, search);
    await screen.findByText("Fallen one");
    expect([...document.querySelectorAll("tbody tr td:first-child")].map((cell) => cell.textContent)).toEqual(["Fallen one", "Kept one"]);
    expect(screen.queryByText(t("mark.yes"))).toBeNull();
    expect(screen.queryByText(t("error.round_running"))).toBeNull();
  });

  it("fills in the end reason and the marks as the round's end and its judge are told", async () => {
    let shown = round({ phase: "running", ending: true, ended: null, end_reason: "" });
    let judged = pending;
    openResult({ [`GET /api/rounds/${ROUND}/`]: () => json(shown), [`GET /api/rounds/${ROUND}/score/`]: () => json(judged) });
    expect(await screen.findByText(t("score.pending"))).toBeTruthy();
    shown = round();
    sendToRound(ROUND, { id: 1, kind: "round.ended", body: { reason: "time_limit" } });
    await vi.waitFor(() => expect(head()).toContain(t("end_reason.time_limit")));
    judged = score;
    sendToRound(ROUND, { id: 2, kind: "round.judged" });
    await vi.waitFor(() => expect(screen.queryByText(t("score.pending"))).toBeNull());
    expect(screen.getAllByText(t("mark.yes")).length).toBeGreaterThan(0);
  });

  it("names the round's problem", async () => {
    openResult({
      [`GET /api/rounds/${ROUND}/`]: () => json(round({ problem: 20 })),
      "GET /api/problems/20/": () => json({ id: 20, title: "Named problem" }),
    });
    await vi.waitFor(() => expect(head()).toContain("Named problem"));
    expect(head()).toContain(t("round.name", { round: ROUND }));
  });

  it("counts down to the judge by the server's clock", async () => {
    vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"] });
    const ahead = Date.now() + 3_600_000;
    const dated = (body: unknown) => {
      const answer = json(body);
      answer.headers.set("Date", new Date(ahead).toUTCString());
      return answer;
    };
    openResult({
      [`GET /api/rounds/${ROUND}/`]: () => dated(round({ judge_at: new Date(ahead + 40_000).toISOString() })),
      [`GET /api/rounds/${ROUND}/score/`]: () => dated(pending),
    });
    const line = new RegExp(t("score.judge_in", { seconds: "(\\d+)" }));
    const left = () => Number(line.exec(screen.getByText(line).textContent!)![1]);
    await screen.findByText(line);
    const first = left();
    expect(Math.abs(40 - first)).toBeLessThan(3);
    act(() => { vi.advanceTimersByTime(5_000); });
    expect(left()).toBe(first - 5);
  });

  it("gives no marks to a round that ended because its Agent failed, and says so", async () => {
    openResult({ [`GET /api/rounds/${ROUND}/`]: () => json(round({ end_reason: "bot_failed" })) });
    expect(await screen.findByText(t("result.bot_failed"))).toBeTruthy();
    expect(head()).toContain(t("end_reason.bot_failed"));
    expect(document.querySelector("table")).toBeNull();
  });

  it.each([
    ["back to the console of the player", "blue-one", [`/rounds/${ROUND}/defence`]],
    ["to no console for a reader who played no side", "admin", []],
  ])("of a round that still runs says so and leads %s, with no next round", async (_where, user, consoles) => {
    openResult({ [`GET /api/rounds/${ROUND}/`]: () => json(round({ phase: "running", ended: null, end_reason: "" })), [`GET /api/rounds/${ROUND}/score/`]: running }, user);
    expect(await screen.findByText(t("error.round_running"))).toBeTruthy();
    expect([link(t("page.attack")), link(t("page.defence"))].filter(Boolean)).toEqual(consoles);
    expect(screen.queryByText(t("result.next_round"))).toBeNull();
  });

  it("has no part for mistakes where none was made, names a few of many customers a deny covered, and says that the mistakes ended the round", () => {
    const addresses = Array.from({ length: 80 }, (_, at) => `10.20.0.${at + 1}`);
    const mistake = { kinds: ["customer_denied" as const], engine: "waf" as const, at: "2026-12-05T00:00:00Z", addresses, requests: [] };
    const page = render(<ScoreReport score={{ ...score, mistakes: [], mistakes_allowed: 3 }} />);
    expect(screen.queryByText(t("result.mistakes_title"))).toBeNull();
    page.rerender(<ScoreReport score={{ ...score, mistakes: [mistake, mistake, mistake], mistakes_allowed: 3 }} />);
    expect(screen.getByText(t("result.mistakes_ended", { allowed: 3 }))).toBeTruthy();
    expect(document.body.textContent).toContain(t("addresses.folded", { shown: "10.20.0.1, 10.20.0.2, 10.20.0.3", rest: 77 }));
    expect(document.body.textContent).not.toContain("10.20.0.4");
  });
});

describe("the address of a round whose rows are gone", () => {
  const gone = { [`GET /api/rounds/${ROUND}/`]: () => refusal(404, "unknown_round"), [`GET /api/rounds/${ROUND}/score/`]: () => refusal(404, "unknown_round") };
  const RECORDS = `GET /api/records/?round=${ROUND}`;

  it("leads to the record kept of it", async () => {
    openResult({ ...gone, [RECORDS]: () => json([{ record: 84, round_number: ROUND }]) });
    await vi.waitFor(() => expect(location.pathname).toBe("/records/84"));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("says that there is no such round when none was kept", async () => {
    openResult({ ...gone, [RECORDS]: () => json([]) });
    expect(await screen.findByText(t("error.unknown_round"))).toBeTruthy();
    expect(location.pathname).toBe(`/rounds/${ROUND}/result`);
  });
});

describe("a newer round with the same player", () => {
  const MINE = "GET /api/rounds/?mine=true";
  const line = (number: number, phase: string) => ({ ...round({ round: number, phase }) });

  it("is told on the result page of who did not open the range, as soon as it is made and as it starts, with the way to the console", async () => {
    let mine = [line(ROUND, "ended"), line(ROUND - 1, "running")];
    openResult({ [MINE]: () => json(mine) });
    await screen.findByText("Accounts, partial");
    expect(screen.queryByText(t("page.defence"))).toBeNull();
    for (const phase of ["created", "running"] as const) {
      mine = [line(ROUND, "ended"), line(ROUND + 1, phase)];
      act(() => sayOn("/api/rounds/stream/", {}));
      await screen.findByText(`${t("round.name", { round: ROUND + 1 })} ${t(`phase.${phase}`)}`);
      expect(link(t("page.defence"))).toBe(`/rounds/${ROUND + 1}/defence`);
    }
  });

  it.each(["red-one", "admin"])("is not looked for on the result page of %s", async (user) => {
    const calls = openResult({ [MINE]: () => json([line(ROUND + 1, "created")]) }, user);
    await screen.findByText("Accounts, partial");
    expect(calls).not.toContain(MINE);
  });
});

describe("after the result", () => {
  it.each([
    ["both players of a 1:1 round", {}, "?matchup=pvp&attack=red-one&defence=blue-one"],
    ["the problem and the level of a round against an Agent", { matchup: "def_vs_bot", problem: 7, players: [{ ...human("attack", ""), client: "bot", username: null, step: "3" }, human("defence", "blue-one")] },
      "?problem=7&matchup=def_vs_bot&step=3&defence=blue-one"],
  ])("the next round on the same range keeps %s", async (_what, more, ask) => {
    openResult({ [`GET /api/rounds/${ROUND}/`]: () => json(round(more)) });
    await screen.findByText(t("result.next_round"));
    expect(link(t("result.next_round"))).toBe(`/allocations/9${ask}`);
    expect([...document.querySelectorAll(".topnav-crumbs a")].map((crumb) => crumb.getAttribute("href"))).toEqual(["/", "/allocations/9"]);
    expect(document.querySelector(".hero-main svg")).toBeNull();
  });

  const LOGS = `GET /api/rounds/${ROUND}/defence/kibana/`;
  const quiet = () => new Promise((resolve) => setTimeout(resolve, 40));

  it.each([
    ["who opened the range", {}],
    ["who joined another's range", { operated: false }],
    ["who played both sides", { matchup: "sandbox", players: [human("attack", "blue-one"), human("defence", "blue-one")] }],
  ])("a defender %s goes back to the round's logs in the console while they are open", async (_who, more) => {
    openResult({ [`GET /api/rounds/${ROUND}/`]: () => json(round(more)), [LOGS]: () => json({ space_url: "about:blank#kibana" }) });
    expect((await screen.findByText(t("result.see_logs"))).closest("a")?.getAttribute("href")).toBe(`/rounds/${ROUND}/defence#kibana`);
    expect(document.querySelectorAll(".hero-actions .btn-primary").length).toBeLessThan(2);
  });

  it.each([
    ["the range was returned", "blue-one", {}, { "GET /api/allocations/9/": () => json(range({ closed: "2026-01-01T00:11:00Z" })) }, 0],
    ["another's range was returned", "blue-one", { operated: false }, { [LOGS]: () => refusal(409, "allocation_closed") }, 1],
    ["a newer round started on the range", "blue-one", {}, { [LOGS]: () => refusal(409, "round_closed") }, 1],
    ["the reader was the attacker", "red-one", {}, {}, 0],
    ["the reader played no side", "admin", {}, {}, 0],
  ] as const)("no way to the logs is shown when %s, and nothing is refused aloud", async (_when, user, more, answers, asked) => {
    const calls = openResult({ [`GET /api/rounds/${ROUND}/`]: () => json(round(more)), ...answers }, user);
    await screen.findByText("Accounts, partial");
    await quiet();
    expect(screen.queryByText(t("result.see_logs"))).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(calls.filter((call) => call === LOGS)).toHaveLength(asked);
  });

  it("a range with a fallen objective can only be returned", async () => {
    const calls = openResult({
      "GET /api/allocations/9/": () => json(range({ objective_fallen: true })),
      "POST /api/allocations/9/close/": () => json(range({ closed: "2026-01-01T00:11:00Z" })),
    });
    fireEvent.click(await screen.findByText(t("lobby.close")));
    expect(screen.queryByText(t("result.next_round"))).toBeNull();
    fireEvent.click(screen.getByText(t("lobby.close_confirm")));
    await vi.waitFor(() => expect(location.pathname).toBe("/"));
    expect(calls.filter((call) => call.startsWith("POST"))).toEqual(["POST /api/allocations/9/close/"]);
  });

  it("one who only played gets no way into the range, which is not read for them", async () => {
    const calls = openResult({ [`GET /api/rounds/${ROUND}/`]: () => json(round({ operated: false })) });
    await screen.findByText("Accounts, partial");
    expect(screen.getByText(t("allocation.name", { allocation: 9 })).closest("a")).toBeNull();
    expect(screen.queryByText(t("result.next_round"))).toBeNull();
    expect(calls).not.toContain("GET /api/allocations/9/");
  });
});

it("opens by itself from the console of a round that ends, with one read each of the round, its score, the side's state and the range", async () => {
  localStorage.setItem(SIGNED_IN_KEY, "1");
  history.replaceState(null, "", `/rounds/${ROUND}/attack`);
  let shown = round({ phase: "running", ended: null, end_reason: "", ends_at: new Date(Date.now() + 600_000).toISOString() });
  const calls = served({
    "GET /api/me/": () => json({ user: "red-one", is_staff: false, must_change_password: false, approved: true, pending_accounts: null }),
    [`GET /api/rounds/${ROUND}/`]: () => json(shown),
    [`GET /api/rounds/${ROUND}/events/`]: () => json({ events: [], next: 0 }),
    [`GET /api/rounds/${ROUND}/attack/state/`]: () => json({ round: ROUND, matchup: "pvp", phase: "running", objectives: [], origins: [], remaining: { origin: null, left: 3, total: 3, spent: [] }, takes_loot: true }),
    [`GET /api/rounds/${ROUND}/score/`]: () => json(pending),
  });
  render(<App />);
  await screen.findByText(t("round.forfeit"));
  const quiet = () => vi.waitFor(async () => {
    const asked = calls.length;
    await new Promise((resolve) => setTimeout(resolve, 40));
    expect(calls).toHaveLength(asked);
  });
  await quiet();
  let before = 0;
  const push = history.pushState.bind(history);
  vi.spyOn(history, "pushState").mockImplementation((...given) => { before = calls.length; push(...given); });
  shown = { ...shown, ending: true };
  sendToRound(ROUND, { id: 7, kind: "round.ended", body: { reason: "time_limit" } });
  await screen.findByText("Accounts, partial");
  expect(location.pathname).toBe(`/rounds/${ROUND}/result`);
  await quiet();
  const after = calls.slice(before);
  expect([`/api/rounds/${ROUND}/`, `/api/rounds/${ROUND}/score/`, `/api/rounds/${ROUND}/attack/state/`, "/api/allocations/9/"].map((path) => after.filter((call) => call === `GET ${path}`).length)).toEqual([1, 1, 1, 1]);
});
