import { refuse, reply } from "../fixture";

export const score = {
  pending: false,
  objectives: {
    lost: [{
      key: "board-auth-user-partial", name: "Board accounts, partial", difficulty: 2, detected: true, responded: true, response_seconds: 43, attributed_marker: "m-7f3a", penalty: false,
      responded_by: { kind: "origin_spent" as const, at: "2026-01-01T03:03:00Z", ip: "5.188.10.10", by: "deny" as const, version: null },
    }],
    kept: [
      { key: "board-auth-user-admin", name: "Board admin account", difficulty: 4 },
      { key: "board-auth-user-full", name: "Board accounts, all", difficulty: 5 },
    ],
    weighted: 1,
  },
  free_actions: {
    by_origin: [
      { ip: "5.188.10.10", actions: 998, alerts: 1996, refused: 998, cases: 0, case_alerts: 0, case_refused: 0, requests: 998, all_alerts: 1996, alerted_requests: 1996, rule_refused: 998, denied: 0, limited: 0 },
      { ip: "181.8.0.10", actions: 12, alerts: 0, refused: 0, cases: 0, case_alerts: 0, case_refused: 0, requests: 12, all_alerts: 0, alerted_requests: 0, rule_refused: 0, denied: 0, limited: 0 },
    ],
  },
};

const at = (minutes: number) => new Date(Date.now() - minutes * 60_000).toISOString();

export const reasonsScore = {
  pending: false,
  objectives: {
    lost: [
      {
        key: "board-auth-user-partial", name: "Board accounts, partial", difficulty: 2, detected: true, responded: true, response_seconds: 0,
        attributed_marker: "m-7f3a", penalty: false, window_actions: 6, detected_by: "ET WEB_SERVER SQL Injection", detected_by_rule: "2006446",
        window_origins: ["5.188.10.10"], missed: [], responded_by: { kind: "origin_spent" as const, at: at(14), ip: "5.188.10.10", by: "deny" as const, version: null },
      },
      {
        key: "board-auth-user-admin", name: "Board admin account", difficulty: 4, detected: true, responded: false, response_seconds: null,
        attributed_marker: "m-8c21", penalty: false, window_actions: 3, detected_by: "ET WEB_SERVER SQL Injection", detected_by_rule: "2006446",
        window_origins: ["181.8.0.10"], missed: [{ why: "version_did_not_refuse" as const, at: at(9), ip: null, version: 2, by: null, replayed: 1196, passed: 18 }], responded_by: null,
      },
      {
        key: "board-auth-user-full", name: "Board accounts, all", difficulty: 5, detected: false, responded: false, response_seconds: null,
        attributed_marker: null, penalty: false, window_actions: 2, detected_by: null, detected_by_rule: null, window_origins: ["181.8.0.10"],
        missed: [{ why: "version_did_not_refuse" as const, at: at(9), ip: null, version: 2, by: null, replayed: 1196, passed: 18 }], responded_by: null,
      },
    ],
    kept: [],
    weighted: 11,
  },
  free_actions: {
    by_origin: [
      { ip: "5.188.10.10", actions: 41, alerts: 12, refused: 4, cases: 3, case_alerts: 3, case_refused: 1, requests: 44, all_alerts: 15, alerted_requests: 15, rule_refused: 3, denied: 2, limited: 0, spent_at: at(14), spent_by: "deny" as const },
      { ip: "181.8.0.10", actions: 12, alerts: 0, refused: 0, cases: 0, case_alerts: 0, case_refused: 0, requests: 12, all_alerts: 0, alerted_requests: 0, rule_refused: 0, denied: 0, limited: 0 },
    ],
  },
};

export const blockingScore = {
  ...score,
  objectives: { lost: [], kept: [...score.objectives.kept, { key: "board-auth-user-partial", name: "Board accounts, partial", difficulty: 2 }], weighted: 0 },
};

export const fixtures = [
  reply("get", "/api/rounds/{round_id}/score/", score),
  reply("get", "/api/rounds/{round_id}/score/", reasonsScore, { variant: "ended" }),
  reply("get", "/api/rounds/{round_id}/score/", () => ({ ...reasonsScore, pending: true, judge_at: new Date(Date.now() + 95_000).toISOString() }), { variant: "r32-judging" }),
  reply("get", "/api/rounds/{round_id}/score/", blockingScore, { variant: "score-blocking" }),
  reply("get", "/api/rounds/{round_id}/score/", () => ({ ...reasonsScore, pending: true }), { variant: "r36-timeout" }),
  reply("get", "/api/rounds/{round_id}/score/", () => ({ ...reasonsScore, pending: true }), { variant: "r34-forfeit" }),
  refuse("get", "/api/rounds/{round_id}/score/", 409, [{ path: "", code: "round_running" }], { variant: "round-running" }),
];
