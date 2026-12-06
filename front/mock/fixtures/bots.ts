import { minutesFromNow, refuse, reply } from "../fixture";
import { score } from "./result";

const pace = (per_window: number, min_gap_s: number) => ({ per_window, window_s: 300, min_gap_s });
const play = (model: string, per_window: number, min_gap_s: number) => ({ model, family: model.split("-")[1] ?? model, pace: pace(per_window, min_gap_s) });

const steps = [
  { id: "1", label: "bot_step.1", attack: play("claude-haiku-5-5", 4, 45), defence: play("claude-haiku-5-5", 4, 45) },
  { id: "2", label: "bot_step.2", attack: play("claude-haiku-5-5", 10, 15), defence: play("claude-sonnet-5-5", 10, 15) },
  { id: "3", label: "bot_step.3", attack: play("claude-haiku-5-5", 30, 3), defence: play("claude-opus-5-5", 30, 3) },
];

const card = {
  id: "A3", technique: "T1190", name: "Exploit Public-Facing Application",
  quote: "Placeholder quote of the technique page.",
  url: "https://attack.mitre.org/versions/v20/techniques/T1190/", object_version: "2.7", release: "v20.1", notice: "mitre.copyright",
};

const timeline = [
  { lane: "attack", kind: "bot_note", at: minutesFromNow(-29), note: "text", text: "Placeholder: reading the events first." },
  { lane: "attack", kind: "tool.started", at: minutesFromNow(-28.5), tool: "sqlmap", run: 4, origin: "5.188.10.10", count: 998, alerted_requests: 998, blocked: 998, rest: 996,
    actions: [{ at: minutesFromNow(-28.5), method: "GET", path: "/search/?q=1", status: 200 }, { at: minutesFromNow(-28.5), method: "GET", path: "/search/?q=1%27%20AND%201=1", status: 403 }] },
  { lane: "attack", kind: "tool.ended", at: minutesFromNow(-28.2), tool: "sqlmap", run: 4, exit_code: 0, stopped_by: null },
  { id: "c0ffee01", lane: "attack", kind: "case", at: minutesFromNow(-28), case: "board-sqli-search", title: "검색창 SQL 인젝션", origin: "5.188.10.10", alerted_requests: 3, tool: "curl", blocked: 0,
    count: 1, rest: 0, actions: [{ at: minutesFromNow(-28), method: "GET", path: "/search/?q=1' OR '1'='1", status: 200 }],
    intents: [{ side: "attack", text: "검색어 파라미터에 SQL 인젝션을 넣어 회원 테이블을 읽으려 함" }] },
  { lane: "defence", kind: "alerts", at: minutesFromNow(-28), engine: "waf", signature: "SQL Injection Attack Detected via libinjection", count: 3, until: minutesFromNow(-27) },
  {
    lane: "defence", kind: "alerts", at: minutesFromNow(-26), engine: "waf", rule: "949110", signature: "Inbound Anomaly Score Exceeded (Total Score: 10)", count: 12, requests: 4, blocked: 0, rules: 3, other_rules: 0,
    origin: "5.188.10.10",
    matched: [
      { rule: "913100", signature: "Found User-Agent associated with security scanner", count: 4 },
      { rule: "942100", signature: "SQL Injection Attack Detected via libinjection", count: 4 },
      { rule: "949110", signature: "Inbound Anomaly Score Exceeded (Total Score: 10)", count: 4 },
    ],
    until: minutesFromNow(-25),
  },
  { lane: "defence", kind: "rule.tested", at: minutesFromNow(-24), test: 3, engine: "waf", ok: true, passed: true },
  { lane: "defence", kind: "rule.applied", at: minutesFromNow(-23), engine: "waf", version: 2, source: "console" },
  { lane: "defence", kind: "defence.mistake", at: minutesFromNow(-22.5), engine: "waf", mistake: "benign_refused", count: 1, left: 2 },
  { lane: "attack", kind: "bot_note", at: minutesFromNow(-22), note: "refused", text: "pace_limited retry_after_s=31" },
  { lane: "attack", kind: "origin.spent", at: minutesFromNow(-21), ip: "5.188.10.10", by: "deny" },
  { lane: "attack", kind: "origin.switched", at: minutesFromNow(-21), ip: "181.8.0.10" },
  { lane: "attack", kind: "free_actions", via: "site", at: minutesFromNow(-15), origin: "181.8.0.10", count: 2, until: minutesFromNow(-12), alerted_requests: 0,
    actions: [{ method: "GET", path: "/search/?q=test'" }, { method: "GET", path: "/?sort=posts_post.id" }],
    intents: [{ side: "attack", text: "새 IP에서 정렬 파라미터가 입력을 그대로 받는지 확인하려 함" }] },
  { lane: "attack", kind: "command.run", at: minutesFromNow(-11.9), command: "clear; sqlmap -u 'http://board.fsl.aps.or.kr/search/?q=1' --batch --dump | tail -30", tool: "sqlmap", origin: "181.8.0.10", count: 1300, alerted_requests: 3, blocked: 0,
    actions: [{ at: minutesFromNow(-11.9), method: "GET", path: "/search/?q=1", status: 200 }, { at: minutesFromNow(-11.9), method: "GET", path: "/search/?q=1%27", status: 500 }], rest: 1298 },
  { id: "curl0901", lane: "attack", kind: "command.run", at: minutesFromNow(-11.5), command: "curl -s 'http://board.fsl.aps.or.kr/search/?q=1%27'", tool: "curl", origin: "181.8.0.10", count: 1, alerted_requests: 1, blocked: 0,
    actions: [{ at: minutesFromNow(-11.5), method: "GET", path: "/search/?q=1%27", status: 500 }], rest: 0 },
  { lane: "defence", kind: "alerts", at: minutesFromNow(-11.3), engine: "waf", rule: "942100", signature: "SQL Injection Attack Detected via libinjection", count: 1, requests: 1, blocked: 0, origin: "181.8.0.10",
    matched: [{ rule: "942100", signature: "SQL Injection Attack Detected via libinjection", count: 1 }], other_rules: 0, for_row: "curl0901" },
  { lane: "attack", kind: "command.run", at: minutesFromNow(-11.4), command: "ls -la" },
  { id: "10075ab1", lane: "attack", kind: "loot.submitted", at: minutesFromNow(-11.2) },
  { lane: "both", kind: "objective.lost", at: minutesFromNow(-11), key: "board-auth-user-partial", name: "Board accounts, partial", taken_by: "10075ab1",
    taken_with: [{ key: "board-auth-user-partial", name: "Board accounts, partial" }, { key: "board-auth-user-admin", name: "Board admin account" }] },
  { lane: "both", kind: "objective.lost", at: minutesFromNow(-11), key: "board-auth-user-admin", name: "Board admin account" },
  { lane: "both", kind: "round.ended", at: minutesFromNow(-10), reason: "all_objectives_lost" },
];

const debrief = {
  round: 40, matchup: "def_vs_bot", pending: false, steps: { attack: "2", defence: null }, card,
  bots: [{ side: "attack", step: "2", model: "claude-haiku-5-5", status: "finished", exit: "success", cost_usd: 0.84, turns: 61, refusals: 0, writing: true }],
  objectives: [
    { key: "board-auth-user-partial", name: "Board accounts, partial", detected: true, responded: true, response_seconds: 43 },
    { key: "board-auth-user-admin", name: "Board admin account", detected: true, responded: false, response_seconds: null },
  ],
  timeline, score,
};

const recordLine = (record: number, round: number) => ({
  record, round_number: round, wargame: "board", problem: 7, problem_title: "Board wargame", matchup: "def_vs_bot", steps: { attack: "2" }, started: minutesFromNow(-90 - record),
  ended: minutesFromNow(-60 - record), end_reason: record % 2 === 0 ? "forfeit_attack" : "time_limit", ended_by: "", ended_by_role: "" as const, incomplete: false,
  attack_player: null, defence_player: "learner-two",
});

export const fixtures = [
  reply("get", "/api/bot-steps/", steps),
  reply("get", "/api/rounds/{round_id}/debrief/", (asked) => ({ ...debrief, round: Number(asked.params.round_id) })),
  reply("get", "/api/rounds/{round_id}/debrief/", (asked) => ({ ...debrief, round: Number(asked.params.round_id), pending: true }), { variant: "debrief-pending" }),
  refuse("get", "/api/rounds/{round_id}/debrief/", 409, [{ path: "", code: "round_running" }], { variant: "round-running" }),
  reply("get", "/api/records/", [recordLine(12, 40), recordLine(11, 38)]),
  reply("get", "/api/records/", [], { variant: "records-empty" }),
  reply("get", "/api/records/", (asked) => {
    const offset = Number(asked.query.get("offset") ?? 0);
    const limit = Number(asked.query.get("limit") ?? 200);
    return Array.from({ length: 120 }, (_, at) => recordLine(200 - at, 300 - at)).slice(offset, offset + limit);
  }, { variant: "records-many" }),
  reply("get", "/api/records/{record_id}/", (asked) => ({
    ...recordLine(Number(asked.params.record_id), 40), card: "A3", score, debrief, bot: {},
  })),
];
