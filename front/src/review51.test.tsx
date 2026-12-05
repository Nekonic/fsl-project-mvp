import { cleanup, render, screen } from "@testing-library/preact";
import { afterEach, describe, expect, it } from "vitest";
import { score } from "../mock/fixtures/result";
import { rowParts } from "./pages/Debrief";
import { ScoreReport } from "./panes/Score";
import { t, tFor } from "./strings";

afterEach(cleanup);

describe("alert counts on the result and the debrief (review r51 T3, T4, T5)", () => {
  it("heads the result's origin column with what it counts: requests that drew an alert", () => {
    const by_origin = [{ ip: "5.188.10.10", actions: 0, alerts: 0, refused: 0, cases: 1, case_alerts: 0, case_refused: 0, requests: 3054, all_alerts: 23318, alerted_requests: 2991, rule_refused: 0, denied: 0, limited: 0 }];
    render(<ScoreReport score={{ ...score, free_actions: { by_origin } }} />);
    expect(screen.getByRole("columnheader", { name: t("r52.col.alerted_requests") })).toBeTruthy();
    expect(screen.getByText("2,991")).toBeTruthy();
    expect(screen.queryByText("23,318")).toBeNull();
  });

  const card = (engine: string) => ({
    lane: "defence", kind: "alerts", at: null, engine, origin: "181.8.0.10", rule: "942100", signature: "SQL Injection", count: 9494, requests: 2723, blocked: 0, rules: 7, other_rules: 2,
    matched: [
      { rule: "942100", signature: "SQL Injection", count: 2729 }, { rule: "949110", signature: "Anomaly Score", count: 2723 }, { rule: "942151", signature: "SQL function", count: 1877 },
      { rule: "933160", signature: "PHP function", count: 1875 }, { rule: "942190", signature: "MSSQL code", count: 270 },
    ],
  });

  it("heads a WAF card with its requests and labels each rule's count as matches, with the rules it left out", () => {
    const said = rowParts(card("waf"));
    expect(said.main).toBe(t("r52.debrief.alerted_requests", { engine: tFor("engine", "waf"), count: "2,723" }));
    expect(said.rules[0]).toBe(t("r49.debrief.rule_alerts", { rule: "942100", signature: "SQL Injection", count: "2,729" }));
    expect(t("r49.debrief.rule_alerts", { rule: "1", signature: "s", count: "2" })).toContain("일치");
    expect(said.rulesMore).toBe(t("r32.debrief.other_rules", { others: "2" }));
    expect(said.facts.map(([label]) => label)).not.toContain(t("r32.debrief.fact.requests"));
  });

  it("gives an IDS card the same lines as a WAF card, with no refusal count the IDS cannot make", () => {
    const said = rowParts({ ...card("ids"), other_rules: 0, matched: [{ rule: "9000001", signature: "SQLi attempt - URI", count: 52 }, { rule: "9000003", signature: "XSS attempt", count: 2 }] });
    expect(said.main).toBe(t("r52.debrief.alerted_requests", { engine: tFor("engine", "ids"), count: "2,723" }));
    expect(said.rules).toEqual([
      t("r49.debrief.rule_alerts", { rule: "9000001", signature: "SQLi attempt - URI", count: "52" }),
      t("r49.debrief.rule_alerts", { rule: "9000003", signature: "XSS attempt", count: "2" }),
    ]);
    expect(said.rulesMore).toBe("");
    expect(said.facts.map(([label]) => label)).not.toContain(t("r32.debrief.fact.blocked"));
  });

  it("names a tool row's alert count as requests that drew an alert", () => {
    const said = rowParts({ lane: "attack", kind: "tool.started", at: null, tool: "sqlmap", run: 4, origin: "181.8.0.10", count: 2747, alerted_requests: 2700, blocked: 0 });
    expect(said.facts).toContainEqual([t("r52.col.alerted_requests"), "2,700건"]);
  });
});
