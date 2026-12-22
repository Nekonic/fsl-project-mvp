import { fireEvent, render, screen, waitFor } from "@testing-library/preact";
import { describe, expect, it, vi } from "vitest";
import { t } from "../strings";
import { secondsFromNow, serveRound } from "../testing/round";
import { bodiesOf, json, refusal } from "../testing/serve";
import { Loot } from "./Loot";

const SUBMIT = "POST attack/loot/";
const FELL = { key: "a", name: "Objective A" };

async function openBox(): Promise<HTMLTextAreaElement> {
  render(<Loot round={7} side="attack" />);
  const box = await screen.findByLabelText<HTMLTextAreaElement>(t("pane.loot"));
  await waitFor(() => expect(box.disabled).toBe(false));
  return box;
}

async function submit(text: string): Promise<HTMLTextAreaElement> {
  const box = await openBox();
  fireEvent.input(box, { target: { value: text } });
  fireEvent.click(screen.getByRole("button", { name: t("loot.submit") }));
  return box;
}

describe("the loot box", () => {
  const SQLMAP = "+----------+----------+\n| username | password |\n+----------+----------+\n| admin    | h1       |\n+----------+----------+";

  it.each([
    [`{"admin": "h1"}`, { admin: "h1" }],
    [`[["admin", "h1"], ["bob", null]]`, [["admin", "h1"], ["bob", null]]],
    [`[{"username": "admin", "password": "h1"}]`, [{ username: "admin", password: "h1" }]],
    [`${SQLMAP}\n`, SQLMAP],
  ])("sends %s", async (text, value) => {
    const served = serveRound({ answers: { [SUBMIT]: () => json({ lost: true, objective: FELL, objectives: [FELL], rows: [] }) } });
    await submit(text);
    await waitFor(() => expect(bodiesOf(served, SUBMIT)).toEqual([{ value }]));
  });

  it.each(["7", "[]", "{}", `[["admin"]]`, `[{"name": "admin"}]`, `{"admin": 1}`, `"admin:h1"`])("empties itself on %s, which holds no account, and says so without sending it", async (text) => {
    const served = serveRound();
    const box = await submit(text);
    expect(await screen.findByText(t("error.loot_format"))).toBeTruthy();
    expect(box.value).toBe("");
    expect(bodiesOf(served, SUBMIT)).toEqual([]);
  });

  it("empties itself on a table the platform finds no accounts in, and names that instead of the format", async () => {
    serveRound({ answers: { [SUBMIT]: () => refusal(400, "loot_not_accounts", "value") } });
    const box = await submit("| author | title |\n|---|---|\n| minseo | one |");
    expect(await screen.findByText(t("error.loot_not_accounts"))).toBeTruthy();
    expect(screen.queryByText(t("error.loot_format"))).toBeNull();
    expect(box.value).toBe("");
  });

  it.each([
    ["before the start", { phase: "created", ends_at: null }, 3, "loot.closed.not_started"],
    ["past the time limit", { ends_at: secondsFromNow(-1) }, 3, "loot.closed.time_up"],
    ["with every IP blocked", {}, 0, "loot.closed.origins_spent"],
  ] as const)("takes nothing %s and says why", async (_when, round, left, why) => {
    serveRound({ round, state: { remaining: { origin: null, left, total: 5, spent: [] } } });
    render(<Loot round={7} side="attack" />);
    expect(await screen.findByText(t(why))).toBeTruthy();
    expect(screen.getByLabelText<HTMLTextAreaElement>(t("pane.loot")).disabled).toBe(true);
  });

  it("closes at the time limit while it is open", async () => {
    vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"] });
    serveRound({ round: { ends_at: secondsFromNow(5) } });
    const box = await openBox();
    await vi.advanceTimersByTimeAsync(6_000);
    expect(await screen.findByText(t("loot.closed.time_up"))).toBeTruthy();
    expect(box.disabled).toBe(true);
  });
});

describe("a submission's result", () => {
  const rows = (...given: Array<[string, string]>) => given.map(([username, verdict]) => ({ username, verdict }));

  it.each([
    ["every objective that fell", { lost: true, objectives: [FELL, { key: "b", name: "Objective B" }], rows: rows(["admin", "matched"]) },
      ["Objective A, Objective B", t("objective.lost")]],
    ["the accounts whose hash is wrong", { refused: "no_match", rows: rows(["alice", "wrong"], ["bob", "wrong"]) },
      [t("loot.wrong_rows", { names: "alice, bob" })]],
    ["the accounts already counted apart from the number of wrong ones", { refused: "already_lost", matched: 1, rows: rows(["alice", "matched"], ["bob", "wrong"]) },
      [t("loot.wrong_count", { count: 1 }), t("loot.already_lost", { matched: 1 })]],
    ["the blank field of each row and how many rows were left unchecked", { refused: "blank_hashes", rows: rows(["", "blank_username"], ["alice", "blank_hash"], ["bob", "unchecked"], ["carol", "unchecked"]) },
      [t("loot.blank_usernames_short", { count: 1 }), t("loot.blank_rows", { names: "alice" }), t("loot.unchecked_count", { count: 2 })]],
  ])("names %s, over an emptied box", async (_what, answer, said) => {
    serveRound({ answers: { [SUBMIT]: () => json({ lost: false, objective: null, objectives: [], matched: 0, ...answer }) } });
    const box = await submit(`{"admin": "h1"}`);
    const results = (await screen.findByText(t("loot.results"))).closest("section")!;
    expect(results.textContent?.replace(/\d\d:\d\d/, "")).toBe([t("loot.results"), ...said].join(""));
    expect(box.value).toBe("");
  });
});
