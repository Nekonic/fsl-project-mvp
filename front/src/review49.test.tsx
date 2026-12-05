import { cleanup, render, screen, waitFor } from "@testing-library/preact";
import { SessionContext } from "./api/hooks";
import { RoundLobby } from "./pages/RoundLobby";
import { afterEach, describe, expect, it, vi } from "vitest";
import { DebriefReport, freeActionLines, LISTED_REQUESTS_AT_MOST, lootRefusedText, matchedRuleLines } from "./pages/Debrief";
import { RuleTestSection } from "./panes/RuleBench";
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

  it("counts the matches of a card of one rule too, since the card's own count is of requests (review r51 T5)", () => {
    expect(matchedRuleLines(card([{ rule: "1001001", signature: "Sort", count: 4 }]))).toEqual([t("r49.debrief.rule_alerts", { rule: "1001001", signature: "Sort", count: "4" })]);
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

describe("WAF rule test of the attacker's requests (review r49 F7)", () => {
  const tally = (count: number, refused: number, denied: number, passed: number) => ({ count, refused, denied, passed, alerted: 0 });
  const result = {
    test: 801, ok: true, passed: true, failed_benign: [], untested_benign: [], denied_customers: [], errors: [], untested: [], against_applied: [],
    cases: [{ case: "a", title: "attack a", malicious: true, sent: true, alerted: false, refused: false, denied: false, corroborated: null, recorded_run: false, kind: "attack" as const, alerts: [] }],
    summary: { attack_cases: tally(1, 0, 0, 1), tool_cases: tally(0, 0, 0, 0), probe_cases: tally(0, 0, 0, 0), benign_cases: tally(0, 0, 0, 0), attacker_requests: tally(3, 1, 1, 1) },
    attacker_requests: { count: 3, replayed: 2, refused: 1, origin_denied: 1, passed: 1, tool_runs: 0, passed_requests: [{ method: "GET", host: "board.com", path: "/a", count: 1 }],
      lines: [
        { method: "GET", host: "board.com", path: "/a", outcome: "passed", count: 1 },
        { method: "GET", host: "board.com", path: "/b", outcome: "denied", count: 1 },
        { method: "GET", host: "board.com", path: "/c", outcome: "refused", count: 1 },
      ] },
  };

  it("gives every outcome of the summary its rows, under the word the attack rows use", () => {
    render(<RuleTestSection engine="waf" stale={false} result={result as never} />);
    const outcomeOf = (path: string) => screen.getByText(`GET board.com${path}`).closest("tr")?.querySelectorAll("td")[1]?.textContent;
    expect(outcomeOf("/a")).toBe(t("rule_test.missed"));
    expect(outcomeOf("/b")).toBe(t("r30.rule_test.deny"));
    expect(outcomeOf("/c")).toBe(t("rule_test.refused"));
    const attackRow = screen.getByText("attack a").closest("tr")?.querySelector(".badges > span")?.textContent;
    expect(attackRow).toBe(t("rule_test.missed"));
    const attackerLine = [...document.querySelectorAll(".stats")].find((one) => one.textContent?.startsWith(t("r40.rule_test.section.attacker")));
    expect(attackerLine?.textContent).toContain(t("rule_test.missed"));
    expect(attackerLine?.textContent).not.toContain(t("rule_test.let_through"));
  });
});

describe("rule test changes against the applied version (review r49 F9)", () => {
  it("names the comparison once, as the column head, not on every row", () => {
    const row = (name: string) => ({ case: name, title: `title ${name}`, malicious: true, sent: true, alerted: false, refused: false, denied: false, corroborated: null, recorded_run: false, kind: "attack" as const, alerts: [] });
    render(<RuleTestSection engine="waf" stale={false} result={{
      test: 802, ok: true, passed: true, failed_benign: [], untested_benign: [], denied_customers: [], errors: [], untested: [],
      cases: [row("one"), row("two"), row("three")],
      against_applied: ["one", "two", "three"].map((name) => ({ case: name, title: `title ${name}`, was: true, now: false })),
    } as never} />);
    expect(screen.getAllByText(t("rule_test.against_applied"))).toHaveLength(1);
    expect(screen.getAllByText("title two")).toHaveLength(2);
  });
});

describe("1:1 range with an empty seat (review r49 F11)", () => {
  const LATER = new Date(Date.now() + 3_600_000).toISOString();
  const seat = (side: string, username: string | null) => ({ side, client: "human", username, bot_name: "", step: "", bot_run: null, left_of_round_s: null });
  const lineWith = (players: unknown[]) => ({ round: 3801, wargame: "board", problem: null, problem_title: null, matchup: "pvp", phase: "created", ending: false, players });
  const session = { me: { user: "red-player", approved: true, is_staff: false, must_change_password: false }, loading: false, reload: () => undefined, signedIn: () => undefined };
  const lobby = (players: unknown[]) => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url.endsWith("/heartbeat/")) return json({ expires_at: LATER });
      if (url === "/api/problems/" || url.startsWith("/api/bot-steps/")) return json([]);
      if (url === "/api/allocations/971/") return json({ allocation: 971, wargame: "board", slot: 1, ready: true, objective_fallen: false, expires_at: LATER, closed: null, ended_rounds: 0, objectives: [], rounds: [lineWith(players)] });
      return json({ errors: [{ path: "", code: "not_found" }] }, 404);
    }));
    history.replaceState(null, "", "/allocations/971");
    return render(<SessionContext.Provider value={session}><RoundLobby params={{ allocation: "971" }} /></SessionContext.Provider>);
  };

  it("names the seat the round waits for in its state, and offers no console yet", async () => {
    lobby([seat("attack", "red-player"), seat("defence", null)]);
    expect(await screen.findByText(t("r49.phase.awaiting", { seat: t("col.defence_player") }))).toBeTruthy();
    expect(screen.queryByText(t("page.attack"))).toBeNull();
    expect(screen.queryByRole("button", { name: t("lobby.start") })).toBeNull();
  });

  it("offers the console beside the start once both seats are filled", async () => {
    lobby([seat("attack", "red-player"), seat("defence", "blue-player")]);
    await screen.findByRole("button", { name: t("lobby.start") });
    await waitFor(() => expect(screen.getByText(t("page.attack")).closest("a")?.getAttribute("href")).toContain("3801"));
    expect(screen.getByText(t("phase.created"))).toBeTruthy();
  });
});
