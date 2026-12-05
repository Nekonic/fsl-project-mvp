import { cleanup, render, screen } from "@testing-library/preact";
import { afterEach, describe, expect, it } from "vitest";
import { actionFacts, lootRefusedText, rowParts } from "./pages/Debrief";
import { addressList, mistakeLines } from "./panes/Mistakes";
import { RuleTestSection } from "./panes/RuleBench";
import { t } from "./strings";

afterEach(() => {
  cleanup();
});

const tally = (count: number, alerted = 0) => ({ count, refused: 0, alerted, denied: 0, passed: count });
const sent = (untested = 0) => ({ count: untested, refused: 0, denied: 0, passed: 0, untested });
const CELLS = [t("r32.debrief.fact.requests"), t("r52.col.alerted_requests"), t("r32.debrief.fact.blocked"), t("r40.debrief.fact.denied")];

function base(extra: Record<string, unknown> = {}) {
  return {
    test: 960, ok: true, passed: false, failed_benign: [], untested_benign: [], denied_customers: [], errors: [], untested: [], against_applied: [], cases: [],
    summary: { attack_cases: tally(0), tool_cases: tally(0), probe_cases: tally(0), benign_cases: tally(7), attacker_requests: sent(), tool_runs: { count: 0, denied: 0, untested: 0 } },
    ...extra,
  };
}

describe("every action row kind shows the same cells (review r55 N4)", () => {
  it("gives a free row and a site pane row 요청, 알림이 난 요청, 룰로 차단 and deny로 막힘", () => {
    const free = { lane: "attack", kind: "free_actions", at: null, origin: "5.188.10.10", count: 3, alerted_requests: 1, blocked: 0, denied: 2, limited: 0, actions: [] };
    const site = { ...free, via: "site" };
    for (const row of [free, site]) {
      expect(actionFacts(row as never).map(([label]) => label)).toEqual(expect.arrayContaining(CELLS));
      expect(rowParts(row as never).facts.map(([label]) => label)).toEqual(expect.arrayContaining(CELLS));
    }
    expect(rowParts(site as never).main).toBe(t("r35.debrief.site_requests"));
  });
});

describe("the rule tests name the same groups and say why one was not tested (review r55 N5)", () => {
  it("counts the attacker requests an IDS test cannot replay once, in one summary line with the reason (user-orders #139)", () => {
    render(<RuleTestSection engine="ids" stale={false} result={base({ passed: true, summary: { ...base().summary, attacker_requests: sent(162) } }) as never} />);
    const heads = [...document.querySelectorAll(".pane-section-head h2")].map((one) => one.textContent ?? "");
    expect(heads).not.toContain(t("r40.rule_test.section.attacker"));
    expect(screen.getByText(t("rule_test.untested_requests.ids", { count: "162" }))).toBeTruthy();
    expect(screen.queryByText(t("rule_test.untested"))).toBeNull();
    expect(document.body.textContent?.split("162").length).toBe(2);
  });

  it("heads the WAF test's untested tool runs 도구 실행 with their reason", () => {
    render(<RuleTestSection engine="waf" stale={false} result={base({ passed: true, untested_tools: [{ tool: "sqlmap", runs: 1, denied: 0 }] }) as never} />);
    const heads = [...document.querySelectorAll(".pane-section-head h2")].map((one) => one.textContent ?? "");
    expect(heads).toContain(t("r42.rule_test.section.tool_runs"));
    expect(heads).not.toContain(t("rule_test.untested"));
    expect(screen.getByText(t("r56.rule_test.untested_runs.waf"))).toBeTruthy();
  });
});

describe("a deny is deny in the compare table (review r55 N6)", () => {
  it("shows deny로 막힘 for a benign case nginx denied", () => {
    const cases = [{ case: "browse", malicious: false, alerted: false, refused: true, denied: true, corroborated: null, recorded_run: false, kind: "benign", sent: false, alerts: [] }];
    render(<RuleTestSection engine="waf" stale={false} result={base({ cases, against_applied: [{ case: "browse", was: false, now: true, was_denied: false, now_denied: true }] }) as never} />);
    const badges = [...document.querySelectorAll(".badges > span")].map((one) => one.textContent ?? "");
    expect(badges).toContain(t("r30.rule_test.deny"));
    expect(badges).not.toContain(t("rule_test.refused"));
  });
});

describe("the debrief names a loot refusal as the console did (review r55 N7)", () => {
  it("says the table had no username and hash columns", () => {
    expect(lootRefusedText({ kind: "loot.refused", reason: "not_accounts" } as never)).toBe(t("debrief.row.loot.refused.not_accounts"));
  });
});

describe("one line for the benign alerts, and the mistake stays after the end (review r55 N8)", () => {
  it("does not repeat the benign count the line above shows", () => {
    render(<RuleTestSection engine="ids" stale={false} result={base({ failed_benign: ["a", "b", "c", "d", "e", "f", "g"], summary: { ...base().summary, benign_cases: tally(7, 7) }, mistake: { counted: true, left: 2 } }) as never} />);
    expect(screen.queryByText(t("rule_test.failed_benign.ids", { count: 7 }), { exact: false })).toBeNull();
    expect(screen.getByText(t("rule_test.mistake.counted", { count: 1 }))).toBeTruthy();
  });

  it("keeps 실수 1회 on the pane once the round has ended", () => {
    render(<RuleTestSection engine="ids" stale ended result={base({ failed_benign: ["a"], mistake: { counted: true, left: 2 } }) as never} />);
    expect(screen.getByText(t("rule_test.mistake.counted", { count: 1 }))).toBeTruthy();
  });
});

describe("a deny of many customers names a few and the count of the rest (review r55 N9)", () => {
  const eighty = Array.from({ length: 80 }, (_, at) => `10.20.${Math.floor(at / 250)}.${(at % 250) + 1}`);

  it("folds the addresses in the mistakes table and the rule test", () => {
    const folded = t("r56.addresses.folded", { shown: eighty.slice(0, 3).join(", "), rest: "77" });
    expect(addressList(eighty)).toBe(folded);
    const [made] = mistakeLines([{ kinds: ["customer_denied"], engine: "waf", test: 1, at: "2026-12-05T00:00:00Z", cases: [], addresses: eighty }]);
    expect(made!.line).toContain(folded);
    expect(made!.line).not.toContain(eighty[3]!);
    render(<RuleTestSection engine="waf" stale={false} result={base({ denied_customers: eighty }) as never} />);
    expect(screen.getByText(t("rule_test.denied_customers", { addresses: folded }), { exact: false })).toBeTruthy();
  });

  it("lists three or fewer addresses as they are", () => {
    expect(addressList(["10.0.0.1", "10.0.0.2"])).toBe("10.0.0.1, 10.0.0.2");
  });
});
