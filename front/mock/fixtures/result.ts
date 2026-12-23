import { refuse, reply } from "../fixture";

export const score = {
  pending: false,
  objectives: {
    lost: [{
      key: "board-auth-user-partial", name: "Accounts, partial", attributed_marker: "m-7f3a", penalty: false,
      fell_at: "2026-01-01T03:04:12Z", submitted_at: "2026-01-01T03:05:00Z", timed_by: "answer" as const,
    }],
    kept: [
      { key: "board-auth-user-admin", name: "Admin account" },
      { key: "board-auth-user-full", name: "Accounts, all" },
    ],
  },
  free_actions: {
    by_origin: [
      { ip: "5.188.10.10", actions: 998, alerts: 1996, refused: 998, cases: 0, case_alerts: 0, case_refused: 0, requests: 998, all_alerts: 1996, rule_refused: 998, denied: 0, limited: 0 },
      { ip: "181.8.0.10", actions: 12, alerts: 0, refused: 0, cases: 0, case_alerts: 0, case_refused: 0, requests: 12, all_alerts: 0, rule_refused: 0, denied: 0, limited: 0 },
    ],
  },
};

const at = (minutes: number) => new Date(Date.now() - minutes * 60_000).toISOString();

export const reasonsScore = {
  pending: false,
  objectives: {
    lost: [
      { key: "board-auth-user-partial", name: "Accounts, partial", attributed_marker: "m-7f3a", penalty: false },
      { key: "board-auth-user-admin", name: "Admin account", attributed_marker: "m-8c21", penalty: false },
      { key: "board-auth-user-full", name: "Accounts, all", attributed_marker: null, penalty: false },
    ],
    kept: [],
  },
  free_actions: {
    by_origin: [
      { ip: "5.188.10.10", actions: 41, alerts: 12, refused: 4, cases: 3, case_alerts: 3, case_refused: 1, requests: 44, all_alerts: 15, rule_refused: 3, denied: 2, limited: 0, spent_at: at(14), spent_by: "deny" as const },
      { ip: "181.8.0.10", actions: 12, alerts: 0, refused: 0, cases: 0, case_alerts: 0, case_refused: 0, requests: 12, all_alerts: 0, rule_refused: 0, denied: 0, limited: 0 },
    ],
  },
};

export const blockingScore = {
  ...score,
  objectives: { lost: [], kept: [...score.objectives.kept, { key: "board-auth-user-partial", name: "Accounts, partial" }] },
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
