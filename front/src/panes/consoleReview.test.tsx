import { cleanup, render, screen } from "@testing-library/preact";
import { afterEach, describe, expect, it } from "vitest";
import { score } from "../../mock/fixtures/result";
import { t } from "../strings";
import { MistakesLine } from "./Mistakes";
import { BenchOutcome, MISTAKES_ALLOWED, RuleTestSection, type RuleBench } from "./RuleBench";
import { ScoreReport } from "./Score";
import { includedWhere } from "./Waf";

afterEach(() => cleanup());

const made = (at: string, address: string) => ({ kinds: ["customer_denied" as const], engine: "waf" as const, test: 1, at, cases: [], addresses: [address] });
const three = [made("2026-12-02T18:50:00Z", "73.0.0.11"), made("2026-12-02T18:51:00Z", "73.0.0.12"), made("2026-12-02T18:52:00Z", "175.192.0.11")];

describe("the chances-left banner", () => {
  it("shows only the chances left, with no fold, no detail and no rule lines", () => {
    const view = render(<MistakesLine mistakes={{ counted: true, allowed: MISTAKES_ALLOWED, left: 0, made: three }} />);
    expect(view.container.textContent).toBe(t("mistakes.left", { left: 0, allowed: MISTAKES_ALLOWED }));
    expect(view.container.querySelector("details, button, [title]")).toBeNull();
  });
});

describe("the result of a round the defender lost by mistakes", () => {
  it("lists the three mistakes that ended it", () => {
    render(<ScoreReport score={{ ...score, mistakes: three }} />);
    expect(screen.getByText(t("result.mistakes_title"))).toBeTruthy();
    expect(screen.getByText(t("result.mistakes_ended", { allowed: MISTAKES_ALLOWED }))).toBeTruthy();
    const said = document.body.textContent ?? "";
    for (const address of ["73.0.0.11", "73.0.0.12", "175.192.0.11"]) expect(said).toContain(address);
  });

  it("says the content differed when two mistakes read the same, and states the penalty rule once with what its dash means", () => {
    const same = (at: string, test: number) => ({ kinds: ["benign_refused" as const], engine: "waf" as const, test, at, cases: [{ case: "board-normal-search", title: "Normal search" }], addresses: [] });
    const lost = score.objectives.lost.map((objective) => ({ ...objective, penalty: true, detected: false, responded: false }));
    render(<ScoreReport score={{ ...score, pending: false, objectives: { ...score.objectives, lost }, mistakes: [same("2026-12-02T18:50:00Z", 701), same("2026-12-02T18:51:00Z", 702), same("2026-12-02T18:52:00Z", 703)] }} />);
    const said = document.body.textContent ?? "";
    expect(said.split(t("mistakes.same_text", { test: 702 })).length).toBe(2);
    expect(said).toContain(t("mistakes.same_text", { test: 703 }));
    expect(said).not.toContain(t("mistakes.same_text", { test: 701 }));
    expect(said.split("대응 없이 잃은 것으로 셉니다").length).toBe(2);
    expect(said).toContain(t("result.penalty_unjudged"));
  });

  it("shows no mistake section when there were none", () => {
    render(<ScoreReport score={score} />);
    expect(screen.queryByText(t("result.mistakes_title"))).toBeNull();
  });
});

describe("a rule test around the round's end", () => {
  const failed = { test: 706, ok: true, passed: false, failed_benign: ["board-normal-search"], untested_benign: [], denied_customers: [], errors: [], cases: [], untested: [], against_applied: [], mistake: null };

  it("says a test that finished after the end was not counted and still states its result", () => {
    render(<RuleTestSection engine="ids" stale ended untestedText="" result={{ ...failed, after_end: true } as never} />);
    expect(screen.getByText(t("rule_test.after_end"))).toBeTruthy();
    expect(document.body.textContent).toContain("board-normal-search");
  });

  it("does not show the in-progress wording once the round has ended", () => {
    const bench = { busy: null, running: true, problems: [], failure: undefined, passed: false, applied: undefined, appliedWithTest: false } as unknown as RuleBench;
    render(<BenchOutcome bench={bench} onReload={() => undefined} ended />);
    expect(screen.queryByText(t("rules.testing"))).toBeNull();
    expect(screen.getByText(t("rules.testing.ended"))).toBeTruthy();
  });
});

describe("where a WAF file is included", () => {
  it("names the server block of a site file and the http block of http.conf", () => {
    expect(includedWhere("/etc/nginx/defence/board.com.conf")).toBe(t("waf.file.server_block", { host: "board.com" }));
    expect(includedWhere("/etc/nginx/defence/http.conf")).toBe(t("waf.file.http_block"));
    expect(includedWhere("/srv/other/board.com.conf")).toBeNull();
  });
});
