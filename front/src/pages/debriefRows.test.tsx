import { readFileSync } from "node:fs";
import { join } from "node:path";
import { cleanup, render, screen } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { actionFacts, Debrief, DebriefReport, factLines, freeActionLines, lootRefusedText, lossOrBlock, matchedRuleLines, rowParts, underTheirRows } from "./Debrief";
import { t, tFor } from "../strings";
import { forgetServerClock } from "../api/serverClock";
import { ScoreReport } from "../panes/Score";
import { forgetRounds } from "../roundMemory";
import { score } from "../../mock/fixtures/result";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
  forgetRounds();
  forgetServerClock();
  try {
    localStorage.clear();
  } catch {
    return;
  }
  history.replaceState(null, "", "/");
});

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

const longPath = `/?${"a&".repeat(500)}sort=a.b`;

const CELLS = [t("requests.label"), t("col.alerted_requests"), t("requests.rule_refused"), t("requests.denied")];

describe("debrief rows", () => {
  it("puts each cell of a long debrief row at the top", () => {
    const css = readFileSync(join(__dirname, "../theme/components.css"), "utf8");
    expect(css).toMatch(/\.table-compact td \{[^}]*vertical-align: top;/);
  });

  it("folds a command's consecutive requests under one head and counts the row's rest once, after the last line", () => {
    const sqlmap = "sqlmap -u https://w1.range.fsl.aps.or.kr/search/?q=1 --dump";
    const row = { lane: "attack", kind: "free_actions", at: null, count: 1305, rest: 1301, actions: [
      { at: "2026-01-01T00:00:00Z", command: sqlmap, method: "GET", path: "/search/?q=1", status: 200 },
      { at: "2026-01-01T00:00:01Z", command: sqlmap, method: "GET", path: "/search/?q=1%27", status: 500 },
      { at: "2026-01-01T00:00:02Z", command: "curl -s https://w1.range.fsl.aps.or.kr/", method: "GET", path: "/", status: 200 },
      { at: "2026-01-01T00:00:03Z", method: "GET", path: "/robots.txt", status: 404 },
    ] };
    expect(freeActionLines(row).map((line) => [line.text, Boolean(line.nested)])).toEqual([
      [sqlmap, false], ["GET /search/?q=1 200", true], ["GET /search/?q=1%27 500", true],
      ["curl -s https://w1.range.fsl.aps.or.kr/", false], ["GET / 200", true],
      ["GET /robots.txt 404", false],
      [t("debrief.more_actions", { count: "1,301" }), false],
    ]);
  });

  it("titles a typed command's row with the command, its own requests under it and the rest counted", async () => {
    const { rowParts } = await import("./Debrief");
    const row = { lane: "attack", kind: "command.run", at: null, command: "clear; sqlmap -u https://w1.range.fsl.aps.or.kr/ --dump | tail -30", tool: "sqlmap", origin: "181.8.0.10", count: 1300, alerted_requests: 3, blocked: 0,
      actions: [{ at: null, method: "GET", path: "/search/?q=1", status: 200 }, { at: null, method: "GET", path: "/search/?q=1%27", status: 500 }], rest: 1298 };
    const said = rowParts(row);
    expect(said.main).toBe("clear; sqlmap -u https://w1.range.fsl.aps.or.kr/ --dump | tail -30");
    expect(said.facts.map(([label]) => label)).toContain(t("requests.label"));
    expect(freeActionLines(row).map((line) => line.text)).toEqual(["GET /search/?q=1 200", "GET /search/?q=1%27 500", t("debrief.more_actions", { count: "1,298" })]);
    expect(rowParts({ lane: "attack", kind: "command.run", at: null, command: "ls -la" }).main).toBe("ls -la");
  });

  it.each(["case", "tool.started", "free_actions"])("lists the %s row's requests and counts the rest from rest", (kind) => {
    const row = { lane: "attack", kind, at: null, case: "c", tool: "sqlmap", run: 1, count: 7, rest: 5, actions: [{ at: null, method: "GET", path: "/", status: 200 }, { at: null, method: "POST", path: "/login/", status: 403 }] };
    expect(freeActionLines(row).map((line) => line.text)).toEqual(["GET / 200", "POST /login/ 403", t("debrief.more_actions", { count: "5" })]);
  });

  it("puts the achieved mark on the objective row only, not on the row that took it", async () => {
    const { DebriefReport } = await import("./Debrief");
    const debrief = { round: 74, matchup: "pvp", pending: false, steps: {}, bots: [], objectives: [{ key: "k1", name: "Accounts", detected: true, responded: false, response_seconds: null }],
      timeline: [{ id: "loot1", lane: "attack", kind: "loot.submitted", at: "2026-01-01T00:01:00Z" }, { lane: "both", kind: "objective.lost", at: "2026-01-01T00:01:00Z", key: "k1", name: "Accounts", taken_by: "loot1", taken_with: [{ key: "k1", name: "Accounts" }] }],
      score: null };
    vi.stubGlobal("fetch", vi.fn(async () => json({ events: [], next: 0 })));
    render(<DebriefReport debrief={debrief as never} />);
    expect(screen.getByText(t("debrief.row.loot.submitted"))).toBeTruthy();
    expect(screen.getAllByText((text) => text.includes("Accounts")).length).toBeGreaterThan(0);
    expect(document.body.textContent).not.toContain("Accounts 달성");
  });

  it("names a loot submission row, never by its code", async () => {
    const { rowParts } = await import("./Debrief");
    expect(rowParts({ lane: "attack", kind: "loot.submitted", at: null }).main).toBe(t("debrief.row.loot.submitted"));
  });

  it("keeps red for losses and blocks only", () => {
    expect(lossOrBlock({ lane: "both", kind: "origin.switched" })).toBe(false);
    expect(lossOrBlock({ lane: "both", kind: "objective.lost" })).toBe(true);
  });

  it("shows the query and status of each request and counts the requests not listed", () => {
    const row = { lane: "attack", kind: "free_actions", at: null, count: 1635, actions: [{ method: "GET", path: "/search/", query: "q=1'", status: 500 }, { method: "GET", path: "/" }] };
    expect(freeActionLines(row).map((line) => line.text)).toEqual(["GET /search/?q=1' 500", "GET /", t("debrief.more_actions", { count: "1,633" })]);
  });

  it("names a shared command once and each request under it", () => {
    const row = { lane: "attack", kind: "free_actions", at: null, count: 2, actions: [
      { command: "curl -s 'https://w1.range.fsl.aps.or.kr/search/?q=1'", method: "GET", path: "/search/?q=1", status: 200 },
      { command: "curl -s 'https://w1.range.fsl.aps.or.kr/search/?q=1'", method: "GET", path: "/search/?q=1%27", status: 500 },
    ] };
    expect(freeActionLines(row).map((line) => [line.text, Boolean(line.nested)])).toEqual([
      ["curl -s 'https://w1.range.fsl.aps.or.kr/search/?q=1'", false], ["GET /search/?q=1 200", true], ["GET /search/?q=1%27 500", true],
    ]);
  });

  it("names a command or tool again when another line came between two of its requests", () => {
    const row = { lane: "attack", kind: "free_actions", at: null, count: 4, rest: 0, actions: [
      { at: "2026-01-01T00:00:00Z", command: "curl -s https://w1.range.fsl.aps.or.kr/a", method: "GET", path: "/a", status: 200 },
      { at: "2026-01-01T00:00:01Z", method: "GET", path: "/b", status: 200 },
      { at: "2026-01-01T00:00:02Z", command: "curl -s https://w1.range.fsl.aps.or.kr/a", method: "GET", path: "/a", status: 304 },
      { at: "2026-01-01T00:00:03Z", tool: "nikto", method: "GET", path: "/admin/", status: 404 },
    ] };
    expect(freeActionLines(row).map((line) => [line.text, Boolean(line.nested)])).toEqual([
      ["curl -s https://w1.range.fsl.aps.or.kr/a", false], ["GET /a 200", true],
      ["GET /b 200", false],
      ["curl -s https://w1.range.fsl.aps.or.kr/a", false], ["GET /a 304", true],
      ["nikto", false], ["GET /admin/ 404", true],
    ]);
  });
});

describe("the debrief table", () => {
  it("gives the debrief's two team columns the same width", () => {
    const css = readFileSync(join(__dirname, "../theme/components.css"), "utf8");
    expect(css).toMatch(/\.debrief-timeline table \{[^}]*table-layout: fixed;/);
  });

  it("renders a debrief with rows the backend has not sent before, with no error", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json({ events: [], next: 0 })));
    const debrief = { round: 110, matchup: "pvp", pending: true, steps: {}, bots: [], objectives: [], score: null,
      timeline: [{ lane: "attack", kind: "free_actions", via: "site", at: "2026-01-01T00:00:00Z", count: 2, actions: [{ method: "GET", path: "/" }] },
        { lane: "attack", kind: "command.run", at: "2026-01-01T00:00:01Z", command: "ls", matched: [null, { rule: 7 }], alerts: [{ rule: "x" }] }] };
    render(<DebriefReport debrief={debrief as never} />);
    expect(screen.getByText(t("debrief.site_requests", { count: "2" }))).toBeTruthy();
    expect(Debrief).toBeTruthy();
  });

  it("writes every next-IP row in one weight and the round end row from the left like the others", () => {
    const rows = [
      { lane: "both", kind: "origin.switched", at: "2026-01-01T00:01:00Z", ip: "1.128.0.10", by: "deny" },
      { lane: "attack", kind: "origin.switched", at: "2026-01-01T00:02:00Z", ip: "1.128.0.11" },
      { lane: "both", kind: "round.ended", at: "2026-01-01T00:03:00Z", reason: "forfeit_attack" },
    ];
    render(<DebriefReport debrief={{ round: 1, matchup: "pvp", pending: false, steps: {}, timeline: rows, objectives: [], bots: [], score: null } as never} />);
    const next = [...document.querySelectorAll(".debrief-timeline td *")].filter((node) => node.children.length === 0 && (node.textContent ?? "").includes("1.128.0.1"));
    expect(next.length).toBe(2);
    expect(new Set(next.map((node) => node.className.includes("strong") || node.tagName === "B" || node.tagName === "STRONG"))).toEqual(new Set([false]));
    expect(document.querySelector(".lane-shared")).toBeNull();
  });
});

describe("site pane rows in the debrief", () => {
  it("names a site pane row by the site pane, with its origin and alerts", () => {
    const row = { lane: "attack", kind: "free_actions", via: "site", at: "2026-01-01T00:36:26Z", until: "2026-01-01T00:37:18Z", origin: "5.188.10.10", count: 3, alerted_requests: 0,
      actions: [{ method: "GET", path: "/", status: 200 }] };
    const said = rowParts(row);
    expect(said.main).toBe(t("debrief.site_requests", { count: "3" }));
    expect(said.facts.map(([label]) => label)).toContain(t("col.origin_ip"));
  });

  it("puts a site pane alert row under the site pane row it names", () => {
    const rows = [
      { id: "s1", lane: "attack", kind: "free_actions", via: "site_pane", at: "2026-01-01T00:00:01Z", count: 1, actions: [] },
      { lane: "attack", kind: "command.run", id: "c1", at: "2026-01-01T00:00:02Z", command: "curl https://w1.range.fsl.aps.or.kr/" },
      { lane: "defence", kind: "alerts", at: "2026-01-01T00:00:05Z", engine: "waf", count: 1, for_row: "s1" },
    ];
    expect(underTheirRows(rows as never).map((row) => (row as { id?: string; for_row?: string }).id ?? (row as { for_row?: string }).for_row)).toEqual(["s1", "s1", "c1"]);
  });
});

describe("rules under a command", () => {
  it("lists the rules a command's own requests drew under that command", () => {
    const row = { lane: "attack", kind: "command.run", at: null, command: "curl -s https://w1.range.fsl.aps.or.kr/?file=../../etc/passwd", origin: "5.188.10.10", count: 1, alerted_requests: 2,
      matched: [{ rule: "930110", signature: "Path Traversal Attack" }, { rule: "932160", signature: "Remote Command Execution" }] };
    expect(rowParts(row).rules).toEqual([t("debrief.alerts_rule", { rule: "930110", signature: "Path Traversal Attack" }), t("debrief.alerts_rule", { rule: "932160", signature: "Remote Command Execution" })]);
  });
});

describe("rows placed under the row they name, and old forfeits", () => {
  it("puts each alert row right under the command row it names in for_row, with no time of its own", async () => {
    const { underTheirRows } = await import("./Debrief");
    const rows = [
      { id: "c1", lane: "attack", kind: "command.run", at: "2026-01-01T00:00:01Z", command: "curl one" },
      { id: "c2", lane: "attack", kind: "command.run", at: "2026-01-01T00:00:02Z", command: "curl two" },
      { lane: "defence", kind: "alerts", at: "2026-01-01T00:00:03Z", engine: "waf", count: 1, for_row: "c1" },
      { lane: "defence", kind: "alerts", at: "2026-01-01T00:00:04Z", engine: "waf", count: 2, for_row: "gone" },
    ];
    const placed = underTheirRows(rows);
    expect(placed.map((row) => row.id ?? row.for_row)).toEqual(["c1", "c1", "c2", "gone"]);
    expect(placed[1]?.under).toBe(true);
    expect(placed[3]?.under).toBeUndefined();
  });

  it("writes an old round's forfeit in the one forfeit wording", async () => {
    const { endReasonText } = await import("./roundText");
    expect(endReasonText({ end_reason: "forfeit_attack", ended_by: "", ended_by_role: "" })).toBe(t("end_reason.forfeit_attack"));
    expect(endReasonText({ end_reason: "forfeit_defence", ended_by: "", ended_by_role: "" })).toBe(t("end_reason.forfeit_defence"));
  });
});

describe("debrief request lines", () => {
  it("lists the twenty requests the platform sends under their commands and counts the rest in one line", () => {
    const action = (index: number) => ({ at: "2026-01-01T00:00:00Z", command: index < 10 ? "curl one" : "curl two", method: "GET", path: `/p${index}`, status: 200 });
    const row = { lane: "attack", kind: "free_actions", at: null, count: 30, rest: 10, actions: Array.from({ length: 20 }, (_, index) => action(index)) };
    const lines = freeActionLines(row);
    expect(lines.filter((line) => line.text.startsWith("GET ")).map((line) => line.text)).toEqual(Array.from({ length: 20 }, (_, index) => `GET /p${index} 200`));
    expect(lines.filter((line) => line.commandHead).map((line) => line.text)).toEqual(["curl one", "curl two"]);
    expect(lines.at(-1)?.text).toBe(t("debrief.more_actions", { count: "10" }));
    expect(lines.filter((line) => line.more)).toHaveLength(1);
  });

  it("keeps a long request on one cut line and a long typed command to a few lines, so one row never grows the page", () => {
    const command = `clear; python3 -c "print('&'.join(['a']*500))"; curl -s 'https://w1.range.fsl.aps.or.kr${longPath}'`;
    const debrief = { round: 75, matchup: "att_vs_bot", pending: false, steps: {}, bots: [], objectives: [],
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

describe("WAF alert card with more than one rule", () => {
  const card = (matched: unknown[]) => ({ lane: "defence", kind: "alerts", at: null, engine: "waf", origin: "181.8.0.10", count: 4, requests: 4, blocked: 4, rules: matched.length, matched });

  it("counts each rule's alerts when the card holds two rules", () => {
    const lines = matchedRuleLines(card([
      { rule: "200007", signature: "Failed to fully parse request body due to large argument count", count: 2 },
      { rule: "1001001", signature: "Non-identifier characters in sort parameter (ORDER BY injection)", count: 2 },
    ]));
    expect(lines).toEqual([
      t("debrief.rule_alerts", { rule: "200007", signature: "Failed to fully parse request body due to large argument count", count: "2" }),
      t("debrief.rule_alerts", { rule: "1001001", signature: "Non-identifier characters in sort parameter (ORDER BY injection)", count: "2" }),
    ]);
  });

  it("counts the matches of a card of one rule too, since the card's own count is of requests", () => {
    expect(matchedRuleLines(card([{ rule: "1001001", signature: "Sort", count: 4 }]))).toEqual([t("debrief.rule_alerts", { rule: "1001001", signature: "Sort", count: "4" })]);
  });
});

describe("refused loot in the debrief", () => {
  it("says what the loot pane said: the accounts whose hash did not match", () => {
    expect(lootRefusedText({ lane: "attack", kind: "loot.refused", at: null, reason: "no_match", matched: 0, wrong: ["admin"] })).toBe(t("loot.wrong_rows", { names: "admin" }));
  });

  it("keeps the same words for a refusal recorded before the accounts were kept", () => {
    expect(lootRefusedText({ lane: "attack", kind: "loot.refused", at: null, reason: "no_match", matched: 0 })).toBe(t("debrief.row.loot.refused.no_match"));
    expect(t("debrief.row.loot.refused.no_match")).toContain("해시가 맞지 않음");
    expect(t("loot.wrong_rows", { names: "admin" })).toContain("해시가 맞지 않음");
  });
});

describe("alert counts on the result and the debrief", () => {
  it("heads the result's origin column with what it counts: requests that drew an alert", () => {
    const by_origin = [{ ip: "5.188.10.10", actions: 0, alerts: 0, refused: 0, cases: 1, case_alerts: 0, case_refused: 0, requests: 3054, all_alerts: 23318, alerted_requests: 2991, rule_refused: 0, denied: 0, limited: 0 }];
    render(<ScoreReport score={{ ...score, free_actions: { by_origin } }} />);
    expect(screen.getByRole("columnheader", { name: t("col.alerted_requests") })).toBeTruthy();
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
    expect(said.main).toBe(t("debrief.alerted_requests", { engine: tFor("engine", "waf"), count: "2,723" }));
    expect(said.rules[0]).toBe(t("debrief.rule_alerts", { rule: "942100", signature: "SQL Injection", count: "2,729" }));
    expect(t("debrief.rule_alerts", { rule: "1", signature: "s", count: "2" })).toContain("일치");
    expect(said.rulesMore).toBe(t("debrief.other_rules", { others: "2" }));
    expect(said.facts.map(([label]) => label)).not.toContain(t("requests.label"));
  });

  it("gives an IDS card the same lines as a WAF card, with no refusal count the IDS cannot make", () => {
    const said = rowParts({ ...card("ids"), other_rules: 0, matched: [{ rule: "9000001", signature: "SQLi attempt - URI", count: 52 }, { rule: "9000003", signature: "XSS attempt", count: 2 }] });
    expect(said.main).toBe(t("debrief.alerted_requests", { engine: tFor("engine", "ids"), count: "2,723" }));
    expect(said.rules).toEqual([
      t("debrief.rule_alerts", { rule: "9000001", signature: "SQLi attempt - URI", count: "52" }),
      t("debrief.rule_alerts", { rule: "9000003", signature: "XSS attempt", count: "2" }),
    ]);
    expect(said.rulesMore).toBe("");
    expect(said.facts.map(([label]) => label)).not.toContain(t("requests.rule_refused"));
  });

  it("names a tool row's alert count as requests that drew an alert", () => {
    const said = rowParts({ lane: "attack", kind: "tool.started", at: null, tool: "sqlmap", run: 4, origin: "181.8.0.10", count: 2747, alerted_requests: 2700, blocked: 0 });
    expect(said.facts).toContainEqual([t("col.alerted_requests"), "2,700건"]);
  });
});

describe("debrief action rows carry the same refusal cells", () => {
  it("shows deny beside the rules' refusals when both are 0", () => {
    const row = { lane: "attack", kind: "case", at: null, case: "c", tool: "sqlmap", origin: "5.188.10.10", alerted_requests: 3, blocked: 0, denied: 0, limited: 0, actions: [] };
    expect(actionFacts(row as never).slice(-2)).toEqual([[t("requests.rule_refused"), "0건"], [t("requests.denied"), "0건"]]);
  });
});

describe("a debrief rule line", () => {
  it("never breaks between a count and what it counts", () => {
    expect(t("debrief.rule_alerts", { rule: "1", signature: "s", count: "1" })).toContain("1회 일치");
    expect(t("debrief.signature_alerts", { signature: "s", count: "1" })).toContain("1회 일치");
    const strings = readFileSync(`${process.cwd()}/../strings/console.json`, "utf-8");
    expect(strings).not.toMatch(/\}회 /);
  });
});

describe("every action row kind shows the same cells", () => {
  it("gives a free row and a site pane row 요청, 알림이 난 요청, 룰로 차단 and deny로 막힘", () => {
    const free = { lane: "attack", kind: "free_actions", at: null, origin: "5.188.10.10", count: 3, alerted_requests: 1, blocked: 0, denied: 2, limited: 0, actions: [] };
    const site = { ...free, via: "site" };
    for (const row of [free, site]) {
      expect(actionFacts(row as never).map(([label]) => label)).toEqual(expect.arrayContaining(CELLS));
      expect(rowParts(row as never).facts.map(([label]) => label)).toEqual(expect.arrayContaining(CELLS));
    }
    expect(rowParts(site as never).main).toBe(t("debrief.site_requests"));
  });
});

describe("the debrief names a loot refusal as the console did", () => {
  it("says the table had no username and hash columns", () => {
    expect(lootRefusedText({ kind: "loot.refused", reason: "not_accounts" } as never)).toBe(t("debrief.row.loot.refused.not_accounts"));
  });
});

describe("a debrief action row's counts", () => {
  it("puts the origin on a line of its own so the counts after it stay on one line", () => {
    const facts: Array<[string, string]> = [
      [t("col.origin_ip"), "5.188.10.10"], [t("requests.label"), "2건"], [t("col.alerted_requests"), "1건"],
      [t("requests.rule_refused"), "0건"], [t("requests.denied"), "0건"],
    ];
    expect(factLines(facts)).toEqual([facts.slice(0, 1), facts.slice(1)]);
    expect(factLines(facts.slice(1))).toEqual([facts.slice(1)]);
  });
});
