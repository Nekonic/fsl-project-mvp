import { describe, expect, it } from "vitest";
import table from "@strings/console.json";
import { t } from "./strings";

describe("console wording", () => {
  it("gives the home 1:1 card a title that does not repeat its label", () => {
    expect(t("home.pvp_title")).not.toBe(t("matchup.pvp"));
  });

  it("names the lobby player choice by what it asks for, a username", () => {
    expect(t("lobby.player_kind.user")).toContain("아이디");
  });

  it("says the WAF test replays HTTP requests only and where a tool case is checked instead", () => {
    const said = t("rule_test.untested.tool_case");
    expect(said).toContain("HTTP");
    expect(said).toContain("IDS");
  });

  it("states the unresponded-loss weight as counting double, as the problem text and the rule say", () => {
    const rule = t("result.objective_points_rule");
    expect(rule.split("두 배")).toHaveLength(2);
    expect(rule).not.toContain("난이도를 더한 값");
    expect(rule.split("난이도만큼")).toHaveLength(2);
    expect(rule.split("절반")).toHaveLength(2);
  });

  it("states the points a lost objective added as points with the reason", () => {
    expect(t("result.weight_full", { points: 4 })).toBe("4점 (대응 없음)");
    expect(t("result.weight_half", { points: 1 })).toBe("1점 (대응해서 절반)");
  });

  it("labels the VPN confirm presses as presses, with the consequence in the warning beside them", () => {
    expect(t("access.vpn.reissue_confirm")).not.toMatch(/[()]/);
    expect(t("access.vpn.revoke_confirm")).not.toMatch(/[()]/);
    expect(t("access.vpn.replace_warning")).toContain("더 접속할 수 없습니다");
  });

  it("says a CRS 403 from an origin under deny still spends it, and names deny as what the origin hit", () => {
    expect(t("origins.rule.deny_listed")).toContain("403");
    expect(t("origins.rule.deny_listed")).toContain("잃습니다");
    for (const key of ["origins.spent_by.deny", "traffic.spent_by.deny"] as const) expect(t(key)).toContain("deny에 걸림");
    expect(t("debrief.row.origin.spent_by.deny", { ip: "10.0.0.1" })).toContain("deny에 걸림");
  });

  it("says the learner who opened the range starts a round that has not started, as the start permission does", () => {
    expect(t("round.created_detail")).toContain("range를 연 사람");
    expect(t("round.created_detail")).not.toContain("운영자");
  });

  it("tells a learner what probes are missing and who records them when a benign case could not be tested", () => {
    expect(t("rule_test.untested_benign", { cases: "x" })).toContain("미리 기록해 두는 probes");
    expect(t("rule_test.untested_benign", { cases: "x" })).toContain("운영자");
    expect(t("rule_test.untested.not_recorded")).toContain("기록된 probes");
  });

  it("says in one sentence that a tool case's result is the IDS reading the recorded probes again, not this round's traffic", () => {
    const note = t("rule_test.recorded_run_lead");
    expect(note).toContain("도구 케이스");
    expect(note).toContain("probes");
    expect(note).toContain("IDS");
    expect(note).toContain("이번 라운드");
  });
});

const HANGUL_JOINED_BY_DOT = /[가-힣]·[가-힣]/;
const HANGUL_GLOSS_IN_PARENS = /\S\s*\([가-힣\s]+\)/;
const QUOTED_SLOP = ["판정이 아닙니다", "스스로 적은"];
const GLOSS_ALLOWED = new Set(["result.weight_full", "result.weight_half"]);

describe("console wording slop", () => {
  const entries = Object.entries(table as Record<string, string>);

  it("joins no two Hangul words with a middle dot", () => {
    expect(entries.filter(([, text]) => HANGUL_JOINED_BY_DOT.test(text)).map(([key]) => key)).toEqual([]);
  });

  it("puts no Hangul-only gloss in parentheses, apart from the listed reasons after points", () => {
    expect(entries.filter(([key, text]) => HANGUL_GLOSS_IN_PARENS.test(text) && !GLOSS_ALLOWED.has(key)).map(([key]) => key)).toEqual([]);
  });

  it("keeps none of the phrases the user quoted as slop", () => {
    expect(entries.filter(([, text]) => QUOTED_SLOP.some((phrase) => text.includes(phrase))).map(([key]) => key)).toEqual([]);
  });
});
