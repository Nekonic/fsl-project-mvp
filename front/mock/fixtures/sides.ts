import { minutesFromNow, reply } from "../fixture";

const objectives = [
  { key: "board-auth-user-partial", name: "Board accounts, partial", state: "lost" as const, penalty: false },
  { key: "board-auth-user-admin", name: "Board admin account", state: "kept" as const, penalty: false },
  { key: "board-auth-user-full", name: "Board accounts, all", state: "kept" as const, penalty: false },
];

const brief = { title: "Board wargame", summary: "Placeholder summary", body: "Placeholder body" };
const target = { public_url: "https://w1.range.fsl.aps.or.kr/", hosts: ["w1.range.fsl.aps.or.kr"] };

export function objectiveLines(listed: Array<{ key: string; name: string; state: string; penalty: boolean }>) {
  return listed.map((objective) => ({ key: objective.key, name: objective.name, group: "objective" as const, done: objective.state === "lost" && !objective.penalty }));
}

export const remaining = {
  origin: { id: "ar-1", label: "AR", ip: "181.8.0.10" },
  left: 29,
  total: 30,
  spent: ["5.188.10.10"],
  origin_spent: false,
};

const roundState = (round: number) => ({
  round, matchup: "pvp", phase: "running", started: minutesFromNow(-20), ends_at: minutesFromNow(10), end_reason: "", brief, target,
});

const endedRound = (round: number) => ({ ...roundState(round), phase: "ended", ends_at: minutesFromNow(-1), end_reason: "all_objectives_lost" });
const allLost = objectives.map((objective) => ({ ...objective, state: "lost" as const }));

export const fixtures = [
  reply("get", "/api/rounds/{round_id}/defence/state/", (asked) => ({
    ...endedRound(Number(asked.params.round_id)),
    objectives: allLost.map((objective) => ({ ...objective, seen: objective.key !== "board-auth-user-full", penalty: false })),
    ids: { version: 2 },
    waf: { version: 2 },
    alerts_total: 2002,
    mistakes: { counted: true, allowed: 3, left: 3, made: [] },
  }), { variant: "ended" }),
  reply("get", "/api/rounds/{round_id}/attack/state/", (asked) => ({
    ...roundState(Number(asked.params.round_id)),
    objectives,
    origins: [
      { id: "ru-1", label: "RU", ip: "5.188.10.10", spent_at: minutesFromNow(-12), spent_by: "deny" },
      { id: "ar-1", label: "AR", ip: "181.8.0.10", spent_at: null, spent_by: "" },
    ],
    remaining,
    takes_loot: true,
    missions: objectiveLines(objectives),
  })),
  reply("get", "/api/rounds/{round_id}/defence/state/", (asked) => ({
    ...roundState(Number(asked.params.round_id)),
    objectives: objectives.map((objective) => ({ ...objective, seen: false, penalty: false })),
    ids: { version: 2 },
    waf: { version: 2 },
    alerts_total: 2002,
    mistakes: { counted: true, allowed: 3, left: 2, made: [{ kinds: ["customer_denied" as const], engine: "waf" as const, at: minutesFromNow(-4), addresses: ["175.192.0.11"], requests: [] }] },
  })),
  reply("get", "/api/rounds/{round_id}/defence/state/", (asked) => ({
    ...roundState(Number(asked.params.round_id)), phase: "starting", started: null, ends_at: null,
    objectives: objectives.map((objective) => ({ ...objective, state: "kept" as const, seen: null, penalty: false })),
    ids: { version: 1 },
    waf: { version: 1 },
    alerts_total: 0,
    mistakes: { counted: true, allowed: 3, left: 3, made: [] },
  }), { variant: "r36-waiting" }),
  reply("get", "/api/rounds/{round_id}/defence/state/", (asked) => ({
    ...roundState(Number(asked.params.round_id)), ends_at: minutesFromNow(-0.1),
    objectives: objectives.map((objective) => ({ ...objective, seen: true, penalty: false })),
    ids: { version: 1 },
    waf: { version: 2 },
    alerts_total: 120,
    mistakes: { counted: true, allowed: 3, left: 3, made: [] },
  }), { variant: "r36-timeout" }),
  reply("get", "/api/rounds/{round_id}/defence/state/", (asked) => ({
    ...endedRound(Number(asked.params.round_id)),
    objectives: objectives.map((objective) => ({ ...objective, seen: objective.state === "lost" ? true : null, penalty: false })),
    ids: { version: 1 },
    waf: { version: 2 },
    alerts_total: 120,
    mistakes: { counted: true, allowed: 3, left: 3, made: [] },
  }), { variant: "r32-judging" }),
  reply("get", "/api/rounds/{round_id}/defence/state/", (asked) => ({
    ...roundState(Number(asked.params.round_id)),
    objectives: objectives.map((objective) => ({ ...objective, seen: objective.state === "lost" ? true : null, penalty: false })),
    ids: { version: 1 },
    waf: { version: 2 },
    alerts_total: 120,
    mistakes: { counted: true, allowed: 3, left: 3, made: [] },
  }), { variant: "r34-forfeit" }),
  reply("get", "/api/rounds/{round_id}/attack/terminal/", (asked) => ({
    ws_url: `/vm-terminal/attack/${asked.params.round_id}/`,
    ssh: { host: "range.example", port: 2222, user: "kali", private_key: "placeholder-key", expires_at: minutesFromNow(10), target_host: "kali", target_user: "kali" },
    remaining,
  })),
  reply("get", "/api/rounds/{round_id}/defence/waf/terminal/", (asked) => ({
    ws_url: `/vm-terminal/defence/${asked.params.round_id}/`,
    ssh: { host: "range.example", port: 2222, user: "analyst", private_key: "placeholder-key", expires_at: minutesFromNow(10), target_host: "waf", target_user: "analyst" },
  })),
  reply("get", "/api/rounds/{round_id}/defence/ids/terminal/", (asked) => ({
    ws_url: `/vm-terminal/ids/${asked.params.round_id}/`,
    ssh: { host: "range.example", port: 2222, user: "analyst", private_key: "placeholder-key", expires_at: minutesFromNow(10), target_host: "sensor", target_user: "analyst" },
  })),
  reply("get", "/api/rounds/{round_id}/defence/kibana/", (asked) => ({ space_url: `/kibana/s/round-${asked.params.round_id}/app/discover` })),
];
