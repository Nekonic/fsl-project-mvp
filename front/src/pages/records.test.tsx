import { fireEvent, render, screen } from "@testing-library/preact";
import { describe, expect, it, vi } from "vitest";
import { SessionContext } from "../api/hooks";
import { score } from "../../mock/fixtures/result";
import { t } from "../strings";
import { RecordPage, Records, RECORDS_PER_PAGE } from "./Records";

const line = (record: number, more = {}) => ({
  record, round_number: record, wargame: "w1", problem: null, problem_title: "Problem", matchup: "pvp", steps: {}, started: null,
  ended: new Date(Date.UTC(2026, 0, 1) + record * 60_000).toISOString(), end_reason: "time_limit", ended_by: "", ended_by_role: "", incomplete: false, ...more,
});

function serve(answer: (url: URL) => unknown): string[] {
  const calls: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    calls.push(String(input));
    return new Response(JSON.stringify(answer(new URL(String(input), "http://localhost"))), { status: 200, headers: { "Content-Type": "application/json" } });
  }));
  return calls;
}

const column = (label: string) => {
  const at = screen.getAllByRole("columnheader").findIndex((head) => head.textContent === label);
  return at < 0 ? null : [...document.querySelectorAll(`tbody tr td:nth-child(${at + 1})`)].map((cell) => cell.textContent);
};

describe("the records", () => {
  it("come fifty at a time, moved through by the address", async () => {
    const calls = serve((url) => {
      const offset = Number(url.searchParams.get("offset"));
      return Array.from({ length: 120 }, (_, at) => line(120 - at)).slice(offset, offset + Number(url.searchParams.get("limit")));
    });
    render(<Records params={{}} />);
    await screen.findByText("120");
    expect(document.querySelectorAll("tbody tr")).toHaveLength(RECORDS_PER_PAGE);
    expect(screen.queryByText(t("records.page_previous"))).toBeNull();
    fireEvent.click(screen.getByText(t("records.page_next")));
    await screen.findByText("70");
    expect(location.search).toBe("?page=2");
    fireEvent.click(screen.getByText(t("records.page_next")));
    await screen.findByText("20");
    expect(document.querySelectorAll("tbody tr")).toHaveLength(20);
    expect(screen.queryByText(t("records.page_next"))).toBeNull();
    expect(calls).toEqual([0, 50, 100].map((offset) => `/api/records/?limit=${RECORDS_PER_PAGE + 1}&offset=${offset}`));
  });

  it("are listed by their end, the latest first and one with no end last", async () => {
    serve(() => [line(1), line(2, { ended: null }), line(3)]);
    render(<Records params={{}} />);
    await screen.findByText("3");
    expect(column(t("col.round"))).toEqual(["3", "1", "2"]);
  });

  it("say how each round ended, and who ended it early", async () => {
    serve(() => [
      line(5),
      line(4, { end_reason: "ended_by_operator", ended_by: "admin", ended_by_role: "staff" }),
      line(3, { end_reason: "ended_by_operator", ended_by: "red-one", ended_by_role: "opener" }),
      line(2, { end_reason: "forfeit_attack", ended_by: "red-one", ended_by_role: "opener" }),
      line(1, { incomplete: true }),
    ]);
    render(<Records params={{}} />);
    await screen.findByText("5");
    expect(column(t("col.result"))).toEqual([
      t("end_reason.time_limit"), "관리자 admin 님이 중간에 끝냄", "red-one 님이 중간에 끝냄", t("end_reason.forfeit_attack"), t("records.incomplete"),
    ]);
  });

  it.each([["staff", true, [["red-one"], [""]]], ["a learner", false, [null, null]]])("name the players to staff only: %s", async (_who, is_staff, named) => {
    serve(() => [line(1, { attack_player: "red-one", defence_player: null })]);
    render(
      <SessionContext.Provider value={{ me: { user: "someone", approved: true, is_staff, must_change_password: false }, loading: false, reload: () => undefined, signedIn: () => undefined }}>
        <Records params={{}} />
      </SessionContext.Provider>,
    );
    await screen.findByText("Problem");
    expect([column(t("col.attack_player")), column(t("col.defence_player"))]).toEqual(named);
  });
});

describe("a record's page", () => {
  it.each([
    ["shows the score that was kept", { score }, "Accounts, partial", null],
    ["says that it was kept before its judge", { incomplete: true, score: null }, t("records.incomplete"), "Accounts, partial"],
    ["gives no marks to a round whose Agent failed", { end_reason: "bot_failed", score }, t("result.bot_failed"), "Accounts, partial"],
  ])("%s", async (_what, more, shown, absent) => {
    serve(() => line(41, more));
    render(<RecordPage params={{ record: "41" }} />);
    expect(await screen.findByText(shown)).toBeTruthy();
    if (absent) expect(screen.queryByText(absent)).toBeNull();
  });
});
