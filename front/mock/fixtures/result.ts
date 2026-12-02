import { refuse, reply } from "../fixture";

export const score = {
  pending: false,
  objectives: {
    lost: [{ key: "board-auth-user-partial", name: "Board accounts, partial", difficulty: 2, detected: true, responded: true, response_seconds: 42.4, attributed_marker: "m-7f3a", penalty: false }],
    kept: [
      { key: "board-auth-user-admin", name: "Board admin account", difficulty: 4 },
      { key: "board-auth-user-full", name: "Board accounts, all", difficulty: 5 },
    ],
    weighted: 1,
  },
  free_actions: {
    by_origin: [
      { ip: "5.188.10.10", actions: 998, alerts: 1996, refused: 998, cases: 0, case_alerts: 0, case_refused: 0 },
      { ip: "181.8.0.10", actions: 12, alerts: 0, refused: 0, cases: 0, case_alerts: 0, case_refused: 0 },
    ],
  },
};

export const blockingScore = {
  ...score,
  objectives: { lost: [], kept: [...score.objectives.kept, { key: "board-auth-user-partial", name: "Board accounts, partial", difficulty: 2 }], weighted: 0 },
};

export const fixtures = [
  reply("get", "/api/rounds/{round_id}/score/", score),
  reply("get", "/api/rounds/{round_id}/score/", blockingScore, { variant: "score-blocking" }),
  refuse("get", "/api/rounds/{round_id}/score/", 409, [{ path: "", code: "round_running" }], { variant: "round-running" }),
];
