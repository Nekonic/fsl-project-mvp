import { cleanup, render, screen } from "@testing-library/preact";
import { afterEach, describe, expect, it } from "vitest";
import { score } from "../mock/fixtures/result";
import { rowParts } from "./pages/Debrief";
import { RuleTestSection } from "./panes/RuleBench";
import { ScoreReport } from "./panes/Score";
import { t, tFor } from "./strings";

afterEach(cleanup);

const tally = (count: number, alerted = 0) => ({ count, refused: 0, alerted, denied: 0, passed: count });

function statLabels(): string[] {
  return [...document.querySelectorAll(".stat-label")].map((one) => one.textContent ?? "");
}

function groupHeads(): string[] {
  return [...document.querySelectorAll("td[colspan]")].map((cell) => cell.textContent ?? "");
}

describe("WAF test of the attacker's own requests, capped (review r51 T1)", () => {
  const longPath = `/?sort=posts_post.id)${"/**/AND/**/1=1".repeat(40)}`;
  const lines = Array.from({ length: 20 }, (_, n) => ({ method: "GET", host: "board.com", path: n === 0 ? longPath : `/p${n}`, outcome: "refused", count: 2 }));
  const result = {
    test: 900, ok: true, passed: true, failed_benign: [], untested_benign: [], denied_customers: [], errors: [], untested: [], against_applied: [], cases: [],
    summary: { attack_cases: tally(0), tool_cases: tally(0), probe_cases: tally(0), benign_cases: tally(0), attacker_requests: { count: 2073, refused: 2073, denied: 0, passed: 0 } },
    attacker_requests: { count: 2073, replayed: 2073, refused: 2073, origin_denied: 0, passed: 0, tool_runs: 0, passed_requests: [], lines, rest: 2033 },
  };

  it("lists the rows the platform sends and counts the rest in requests, as the debrief does", () => {
    render(<RuleTestSection engine="waf" stale={false} result={result as never} />);
    expect(screen.getAllByText(/^GET board\.com/)).toHaveLength(20);
    expect(screen.getByText(t("r33.debrief.more_actions", { count: "2,033" }))).toBeTruthy();
  });

  it("keeps a long request on one cut line with the whole request on hover", () => {
    render(<RuleTestSection engine="waf" stale={false} result={result as never} />);
    const cell = screen.getByText(`GET board.com${longPath}`).closest("td")!;
    expect(cell.classList.contains("cell-cut")).toBe(true);
    expect(cell.getAttribute("title")).toBe(`GET board.com${longPath}`);
  });
});

describe("IDS test summary beside its table (review r51 T2)", () => {
  const row = (name: string, kind: string, alerted: boolean) => ({
    case: name, title: name, malicious: kind !== "benign", alerted, refused: null, corroborated: null, recorded_run: kind === "tool", kind, sent: kind === "attack", denied: false, alerts: [],
  });
  const result = {
    test: 901, ok: true, passed: true, failed_benign: [], untested_benign: [], denied_customers: [], errors: [], untested: [], against_applied: [],
    cases: [row("tool one", "tool", true), row("tool two", "tool", true), row("probe one", "probe", false), row("benign one", "benign", false)],
    summary: { attack_cases: tally(0), tool_cases: tally(2, 2), probe_cases: tally(1), benign_cases: tally(1), attacker_requests: { count: 0, refused: 0, denied: 0, passed: 0 }, tool_runs: { count: 3, denied: 0, untested: 3 } },
    untested_tools: [{ tool: "sqlmap", runs: 3, denied: 0 }],
  };

  it("names each summary count by the group its rows sit under in the table", () => {
    render(<RuleTestSection engine="ids" stale={false} result={result as never} />);
    expect(groupHeads()).toEqual([t("case_kind.tool"), t("r25.case_kind.probe"), t("case_kind.benign")]);
    const labels = statLabels();
    expect(labels.slice(0, 3)).toEqual([t("r52.rule_test.count.tool_alerted"), t("r26.rule_test.count.probe_alerted"), t("rule_test.count.benign_alerted")]);
    expect(labels).not.toContain(t("rule_test.count.attack_alerted"));
    expect(screen.getByText("2/2")).toBeTruthy();
  });

  it("gives the tool runs it could not test their own summary line, with no deny count the IDS cannot have", () => {
    render(<RuleTestSection engine="ids" stale={false} result={result as never} />);
    expect(statLabels().slice(3)).toEqual([t("r42.rule_test.section.tool_runs"), t("rule_test.untested")]);
    expect(screen.getByText(t("r26.rule_test.tool_runs", { tool: "sqlmap", runs: "3" }))).toBeTruthy();
  });
});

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
