import { cleanup, render, screen } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { DebriefReport, freeActionLines, LISTED_REQUESTS_AT_MOST, lootRefusedText, matchedRuleLines } from "./pages/Debrief";
import { t } from "./strings";

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const longPath = `/?${"a&".repeat(500)}sort=a.b`;

describe("debrief request lines (review r49 F4)", () => {
  it("lists at most the first 20 requests of a row and counts the rest in one line", () => {
    const requests = (from: number) => Array.from({ length: 10 }, (_, index) => ({ method: "GET", path: `/p${from + index}`, status: 200 }));
    const row = { lane: "attack", kind: "free_actions", at: null, count: 30, actions: [
      { command: "curl one", requests: requests(0) }, { command: "curl two", requests: requests(10) }, { command: "curl three", requests: requests(20) },
    ] };
    const lines = freeActionLines(row);
    const requestLines = lines.filter((line) => line.text.startsWith("GET "));
    expect(requestLines).toHaveLength(LISTED_REQUESTS_AT_MOST);
    expect(requestLines.at(-1)?.text).toBe("GET /p19 200");
    expect(lines.map((line) => line.text)).not.toContain("curl three");
    expect(lines.at(-1)?.text).toBe(t("r33.debrief.more_actions", { count: "10" }));
  });

  it("keeps a long request on one cut line and a long typed command to a few lines, so one row never grows the page", () => {
    const command = `clear; python3 -c "print('&'.join(['a']*500))"; curl -s 'http://board.com${longPath}'`;
    const debrief = { round: 75, matchup: "att_vs_bot", pending: false, steps: {}, card: null, bots: [], objectives: [],
      timeline: [{ lane: "attack", kind: "command.run", at: "2026-01-01T00:01:00Z", command, tool: "curl", origin: "181.8.0.10", count: 1, actions: [{ at: null, method: "GET", path: longPath, status: 400 }] }],
      score: null };
    vi.stubGlobal("fetch", vi.fn(async () => json({ events: [], next: 0 })));
    render(<DebriefReport debrief={debrief as never} />);
    const request = screen.getByText(`GET ${longPath} 400`);
    expect(request.classList.contains("ellipsis")).toBe(true);
    const typed = screen.getByText(command);
    expect(typed.classList.contains("clamp")).toBe(true);
  });
});

describe("WAF alert card with more than one rule (review r49 F5)", () => {
  const card = (matched: unknown[]) => ({ lane: "defence", kind: "alerts", at: null, engine: "waf", origin: "181.8.0.10", count: 4, requests: 4, blocked: 4, rules: matched.length, matched });

  it("counts each rule's alerts when the card holds two rules", () => {
    const lines = matchedRuleLines(card([
      { rule: "200007", signature: "Failed to fully parse request body due to large argument count", count: 2 },
      { rule: "1001001", signature: "Non-identifier characters in sort parameter (ORDER BY injection)", count: 2 },
    ]));
    expect(lines).toEqual([
      t("r49.debrief.rule_alerts", { rule: "200007", signature: "Failed to fully parse request body due to large argument count", count: "2" }),
      t("r49.debrief.rule_alerts", { rule: "1001001", signature: "Non-identifier characters in sort parameter (ORDER BY injection)", count: "2" }),
    ]);
  });

  it("leaves the count off a card of one rule, where the card's own count already says it", () => {
    expect(matchedRuleLines(card([{ rule: "1001001", signature: "Sort", count: 4 }]))).toEqual([t("r23.debrief.row.alerts_rule", { rule: "1001001", signature: "Sort" })]);
  });
});

describe("refused loot in the debrief (review r49 F6)", () => {
  it("says what the loot pane said: the accounts whose hash did not match", () => {
    expect(lootRefusedText({ lane: "attack", kind: "loot.refused", at: null, reason: "no_match", matched: 0, wrong: ["admin"] })).toBe(t("r28.loot.wrong_rows", { names: "admin" }));
  });

  it("keeps the same words for a refusal recorded before the accounts were kept", () => {
    expect(lootRefusedText({ lane: "attack", kind: "loot.refused", at: null, reason: "no_match", matched: 0 })).toBe(t("debrief.row.loot.refused.no_match"));
    expect(t("debrief.row.loot.refused.no_match")).toContain("해시가 맞지 않음");
    expect(t("r28.loot.wrong_rows", { names: "admin" })).toContain("해시가 맞지 않음");
  });
});
