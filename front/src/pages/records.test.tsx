import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/preact";
import { describe, expect, it } from "vitest";
import { score } from "../../mock/fixtures/result";
import { t } from "../strings";
import { json, serve } from "../testing/serve";
import { SignedIn } from "../testing/signedIn";
import { RecordPage, Records, RECORDS_PER_PAGE } from "./Records";

const line = (record: number, more = {}) => ({
  record, round_number: record, wargame: "w1", problem: null, problem_title: "Problem", matchup: "pvp", steps: {}, started: null,
  ended: new Date(Date.UTC(2026, 0, 1) + record * 60_000).toISOString(), end_reason: "time_limit", ended_by: "", ended_by_role: "", incomplete: false, ...more,
});

const served = (body: unknown) => serve({}, "", () => json(body));

const column = (label: string) => {
  const at = screen.getAllByRole("columnheader").findIndex((head) => head.textContent === label);
  return at < 0 ? null : [...document.querySelectorAll(`tbody tr td:nth-child(${at + 1})`)].map((cell) => cell.textContent);
};

describe("the records", () => {
  it("come fifty at a time, moved through by the address", async () => {
    const asked: string[] = [];
    serve({
      "GET /api/records/": (_body, call) => {
        asked.push(call);
        const [limit, offset] = ["limit", "offset"].map((name) => Number(new URLSearchParams(call.split("?")[1]).get(name))) as [number, number];
        return json(Array.from({ length: 120 }, (_, at) => line(120 - at)).slice(offset, offset + limit));
      },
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
    expect(asked).toEqual([0, 50, 100].map((offset) => `GET /api/records/?limit=${RECORDS_PER_PAGE + 1}&offset=${offset}`));
  });

  it("are listed by their end, the latest first and one with no end last", async () => {
    served([line(1), line(2, { ended: null }), line(3)]);
    render(<Records params={{}} />);
    await screen.findByText("3");
    expect(column(t("col.round"))).toEqual(["3", "1", "2"]);
  });

  it("say how each round ended, and who ended it early", async () => {
    served([
      line(6, { end_reason: "forfeit_attack", matchup: "sandbox" }),
      line(5),
      line(4, { end_reason: "ended_by_operator", ended_by: "admin", ended_by_role: "staff" }),
      line(3, { end_reason: "ended_by_operator", ended_by: "red-one", ended_by_role: "opener" }),
      line(2, { end_reason: "forfeit_attack", ended_by: "red-one", ended_by_role: "opener" }),
      line(1, { incomplete: true }),
    ]);
    render(<Records params={{}} />);
    await screen.findByText("5");
    expect(column(t("col.result"))).toEqual([
      t("round.forfeit"), t("end_reason.time_limit"), "관리자 admin 님이 중간에 끝냄", "red-one 님이 중간에 끝냄", t("end_reason.forfeit_attack"), t("records.incomplete"),
    ]);
  });

  it("of one player are asked for by staff alone, from the first page, and the pages keep the name", async () => {
    const asked: string[] = [];
    serve({ "GET /api/records/": (_body, call) => { asked.push(call); return json(Array.from({ length: 51 }, (_, at) => line(100 - at))); } });
    history.replaceState(null, "", "/records?page=3");
    render(<SignedIn user="someone" staff><Records params={{}} /></SignedIn>);
    await screen.findByText("100");
    fireEvent.input(screen.getByLabelText(t("records.player")), { target: { value: " red-one " } });
    fireEvent.click(screen.getByText(t("records.search")));
    await waitFor(() => expect(asked.at(-1)).toBe("GET /api/records/?limit=51&offset=0&player=red-one"));
    fireEvent.click(await screen.findByText(t("records.page_next")));
    await waitFor(() => expect(asked.at(-1)).toBe("GET /api/records/?limit=51&offset=50&player=red-one"));
    cleanup();
    render(<SignedIn user="someone"><Records params={{}} /></SignedIn>);
    await screen.findByText("100");
    expect(screen.queryByLabelText(t("records.player"))).toBeNull();
  });

  it("tell a learner their role and their opponent, and staff who played each side", async () => {
    const lines = [
      line(4, { attack_player: "red-one", defence_player: "blue-one" }),
      line(3, { matchup: "def_vs_bot", steps: { attack: "2" }, attack_player: null, defence_player: "blue-one" }),
      line(2, { matchup: "sandbox", attack_player: "blue-one", defence_player: "blue-one" }),
      line(1, { matchup: "atk_vs_bot", attack_player: "blue-one", defence_player: null }),
    ];
    const agent = t("lobby.player.step", { step: t("bot_step.2") });
    const columns = ["col.role", "round.opponent", "col.attack_player", "col.defence_player", "col.matchup"] as const;
    const shown = async (staff: boolean) => {
      served(lines);
      render(<SignedIn user="blue-one" staff={staff}><Records params={{}} /></SignedIn>);
      await screen.findByText("4");
      const read = columns.map((key) => column(t(key)));
      cleanup();
      return read;
    };
    expect(await shown(false)).toEqual([
      [t("side.defence"), t("side.defence"), t("side.both"), t("side.attack")], ["red-one", agent, "", t("lobby.player.bot")], null, null, null,
    ]);
    expect(await shown(true)).toEqual([
      null, null, ["red-one", agent, "blue-one", "blue-one"], ["blue-one", "blue-one", "blue-one", t("lobby.player.bot")], null,
    ]);
  });

  it.each([["1:1 rounds alone", {}, null], ["a round of a problem", { problem_title: "Problem" }, ["", "Problem"]]])(
    "have the column of the problem only where it holds something: %s", async (_what, more, shown) => {
      served([line(2, { problem_title: null }), line(1, { problem_title: null, ...more })]);
      render(<Records params={{}} />);
      await screen.findByText("2");
      expect(column(t("col.problem"))).toEqual(shown);
    });
});

describe("a record's page", () => {
  it.each([
    ["shows the score that was kept", { score }, "Accounts, partial", null],
    ["marks what was kept of a judged round as not taken", { score: { ...score, objectives: { lost: [], kept: score.objectives.kept.slice(0, 1) } } }, t("mark.no"), t("mark.yes")],
    ["leaves what was kept unmarked in a record kept before its judge", { incomplete: true, score }, t("mark.yes"), t("mark.no")],
    ["says that it was kept before its judge", { incomplete: true, score: null }, t("records.incomplete"), "Accounts, partial"],
    ["gives no marks to a round whose Agent failed", { end_reason: "bot_failed", score }, t("result.bot_failed"), "Accounts, partial"],
    ["says that it was judged without all of its logs", { score: { ...score, judged_without_logs: true } }, t("result.judged_without_logs"), null],
    ["says nothing of the logs where the record holds nothing of them", { score }, "Accounts, partial", t("result.judged_without_logs")],
  ])("%s", async (_what, more, shown, absent) => {
    served(line(41, more));
    render(<RecordPage params={{ record: "41" }} />);
    expect(await screen.findByText(shown)).toBeTruthy();
    if (absent) expect(screen.queryByText(absent)).toBeNull();
  });

  it.each([
    ["both players of a 1:1 round", { attack_player: "red-one", defence_player: "blue-one" }, "공격 플레이어 red-one방어 플레이어 blue-one"],
    ["the player it knows", { attack_player: null, defence_player: "blue-one" }, "방어 플레이어 blue-one"],
    ["the Agent and its level", { matchup: "def_vs_bot", steps: { attack: "2" }, defence_player: "blue-one" }, "공격 Agent 2단계방어 플레이어 blue-one"],
    ["the Agent alone where no level was kept", { matchup: "atk_vs_bot", attack_player: "red-one" }, "공격 플레이어 red-one방어 Agent"],
  ])("names how the round ended and %s", async (_who, more, players) => {
    served(line(41, { end_reason: "defender_failed", score, ...more }));
    render(<RecordPage params={{ record: "41" }} />);
    await screen.findByText("Accounts, partial");
    const [ended, played] = [...document.querySelectorAll(".hero-lead")].map((lead) => lead.textContent);
    expect(ended).toContain(t("end_reason.defender_failed"));
    expect(played).toBe(players);
  });
});
