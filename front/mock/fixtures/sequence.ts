import type { components } from "../../src/api/schema";
import { minutesFromNow, reply, type Fixture } from "../fixture";

export const SEQUENCE_STEPS = ["waiting", "starting", "running", "ip-lost", "last-minute", "ending", "pending", "judged"] as const;
export const SEQUENCE_SEATS = ["opener", "joiner"] as const;

export type SequenceStep = (typeof SEQUENCE_STEPS)[number];
export type SequenceSeat = (typeof SEQUENCE_SEATS)[number];

export function sequenceVariant(seat: SequenceSeat, step: SequenceStep): string {
  return `seq-${seat}-${step}`;
}

const STARTED_AT = new Date(Date.now() - 5 * 60_000).toISOString();

function reached(step: SequenceStep, since: SequenceStep): boolean {
  return SEQUENCE_STEPS.indexOf(step) >= SEQUENCE_STEPS.indexOf(since);
}

const OBJECTIVES = [
  { key: "board-auth-user-partial", name: "Accounts, partial" },
  { key: "board-auth-user-admin", name: "Admin account" },
  { key: "board-auth-user-full", name: "Accounts, all" },
];

function phaseOf(step: SequenceStep): "created" | "starting" | "running" | "ended" {
  if (step === "waiting") return "created";
  if (step === "starting") return "starting";
  return reached(step, "pending") ? "ended" : "running";
}

function endsAtOf(step: SequenceStep): string | null {
  if (!reached(step, "running")) return null;
  if (step === "last-minute") return minutesFromNow(0.5);
  if (step === "ending") return minutesFromNow(-0.1);
  if (reached(step, "pending")) return minutesFromNow(-1);
  return minutesFromNow(10);
}

function judgeAtOf(step: SequenceStep): string | null {
  if (step === "pending") return minutesFromNow(1.5);
  if (step === "judged") return minutesFromNow(-0.5);
  return null;
}

function roundOf(round: number, seat: SequenceSeat, step: SequenceStep) {
  const ended = reached(step, "pending");
  return {
    round, allocation: 12, wargame: "w1", problem: null, matchup: "pvp", phase: phaseOf(step), ending: step === "ending",
    players: [
      { side: "attack" as const, client: "human" as const, username: "learner-two", bot_name: "", step: "", bot_run: null, left_of_round_s: null },
      { side: "defence" as const, client: "human" as const, username: "learner-one", bot_name: "", step: "", bot_run: null, left_of_round_s: null },
    ],
    started: reached(step, "starting") ? STARTED_AT : null, starting_since: step === "starting" ? STARTED_AT : null, ends_at: endsAtOf(step), ended: ended ? minutesFromNow(-1) : null,
    end_reason: ended ? "time_limit" : "", ended_by: "", ended_by_role: "" as const, operated: seat === "opener", judge_at: judgeAtOf(step),
  };
}

function objectivesOf(step: SequenceStep, judged: boolean) {
  return OBJECTIVES.map((objective, index) => {
    const lost = index === 0 && reached(step, "last-minute");
    return { ...objective, state: lost ? "lost" as const : "kept" as const, seen: lost ? (judged ? true : null) : false, penalty: false };
  });
}

function sideStateOf(round: number, step: SequenceStep) {
  return {
    round, matchup: "pvp", phase: phaseOf(step), started: reached(step, "starting") ? STARTED_AT : null, ends_at: endsAtOf(step),
    end_reason: reached(step, "pending") ? "time_limit" : "",
    brief: { title: "First wargame", summary: "Placeholder summary", body: "Placeholder body" },
    target: { public_url: "https://w1.range.fsl.aps.or.kr/", hosts: ["w1.range.fsl.aps.or.kr"] },
    objectives: objectivesOf(step, step === "judged"),
  };
}

const ORIGINS = [
  { id: "ru-1", label: "RU", ip: "5.188.10.10" },
  { id: "ar-1", label: "AR", ip: "181.8.0.10" },
  { id: "br-1", label: "BR", ip: "177.54.0.10" },
  { id: "vn-1", label: "VN", ip: "113.160.0.10" },
  { id: "id-1", label: "ID", ip: "36.128.0.10" },
];

function attackStateOf(round: number, step: SequenceStep) {
  const filled = reached(step, "running");
  const spent = reached(step, "ip-lost") ? 2 : 0;
  return {
    ...sideStateOf(round, step),
    origins: filled ? ORIGINS.map((origin, index) => ({
      ...origin, spent_at: index < spent ? minutesFromNow(-3 + index) : null, spent_by: index < spent ? (index === 0 ? "deny" : "limit_req") : "",
    })) : [],
    remaining: filled ? { origin: ORIGINS[spent]!, left: ORIGINS.length - spent, total: ORIGINS.length, spent: ORIGINS.slice(0, spent).map((one) => one.ip), origin_spent: false }
      : { origin: null, left: 0, total: 0, spent: [], origin_spent: false },
    takes_loot: true,
    missions: [],
  };
}

function defenceStateOf(round: number, step: SequenceStep) {
  return {
    ...sideStateOf(round, step),
    ids: { version: reached(step, "starting") ? 1 : 0 },
    waf: { version: reached(step, "running") ? 1 : 0 },
    alerts_total: reached(step, "running") ? 12 : 0,
    mistakes: { counted: true, allowed: 3, left: 3, made: [] },
  };
}

function versionsOf(step: SequenceStep, engine: "ids" | "waf") {
  const from: SequenceStep = engine === "ids" ? "starting" : "running";
  if (!reached(step, from)) return [];
  return [{ version: 1, applied_at: STARTED_AT, sha: engine === "ids" ? "a03c9e1d22f84b10" : "17ac5e0b9d3f6a21", source: "setup" as const }];
}

const TIMELINE: Array<{ kind: components["schemas"]["EventKindEnum"]; from: SequenceStep }> = [
  { kind: "round.started", from: "running" },
  { kind: "rule.applied", from: "running" },
  { kind: "origin.spent", from: "ip-lost" },
  { kind: "origin.spent", from: "ip-lost" },
  { kind: "objective.lost", from: "last-minute" },
  { kind: "player.joined", from: "ending" },
  { kind: "round.ended", from: "pending" },
  { kind: "round.judged", from: "judged" },
];

function eventsOf(step: SequenceStep) {
  return TIMELINE.map((event, index) => ({ ...event, id: index + 1 })).filter((event) => reached(step, event.from))
    .map(({ id, kind }) => ({ id, kind, at: STARTED_AT, player_side: null, body: {} }));
}

function eventPage(step: SequenceStep, query: URLSearchParams) {
  const all = eventsOf(step);
  const last = all.length ? all[all.length - 1]!.id : 0;
  if (query.get("tail")) return { events: [], next: last, more: false, judged: step === "judged" };
  const after = Number(query.get("after") ?? 0);
  const kinds = query.get("kinds");
  const wanted = kinds ? new Set(kinds.split(",")) : null;
  const events = all.filter((event) => event.id > after && (!wanted || wanted.has(event.kind)));
  return { events, next: Math.max(after, last), more: false, judged: step === "judged" };
}

const LOST_JUDGED = {
  key: OBJECTIVES[0]!.key, name: OBJECTIVES[0]!.name, detected: true, responded: true, response_seconds: 42, attributed_marker: "m-7f3a", penalty: false,
  window_actions: 6, detected_by: "ET WEB_SERVER SQL Injection", detected_by_rule: "2006446", window_origins: ["5.188.10.10"],
  responded_by: { kind: "origin_spent" as const, at: minutesFromNow(-3), ip: "5.188.10.10", by: "deny" as const, version: null },
};

function scoreOf(step: SequenceStep) {
  const judged = step === "judged";
  return {
    pending: !judged,
    judge_at: judgeAtOf(step),
    objectives: {
      lost: [judged ? LOST_JUDGED : { ...LOST_JUDGED, detected: false, responded: false, response_seconds: null, responded_by: null }],
      kept: OBJECTIVES.slice(1),
    },
    free_actions: {
      by_origin: ORIGINS.slice(0, 3).map((origin, index) => ({
        ip: origin.ip, actions: 20 - index * 5, alerts: 6 - index * 2, refused: index === 0 ? 3 : 0, cases: 0, case_alerts: 0, case_refused: 0,
        requests: 20 - index * 5, all_alerts: 6, alerted_requests: 6 - index * 2, rule_refused: index === 0 ? 3 : 0, denied: 0, limited: 0,
        spent_at: index < 2 ? minutesFromNow(-3 + index) : null, spent_by: index < 2 ? (index === 0 ? "deny" as const : "limit_req" as const) : null,
      })),
    },
  };
}

function stepFixtures(seat: SequenceSeat, step: SequenceStep): Fixture[] {
  const variant = sequenceVariant(seat, step);
  const user = seat === "opener" ? "learner-one" : "learner-two";
  return [
    reply("get", "/api/me/", { user, is_staff: false, must_change_password: false, approved: true }, { variant }),
    reply("get", "/api/rounds/{round_id}/", (asked) => roundOf(Number(asked.params.round_id), seat, step), { variant }),
    reply("get", "/api/rounds/{round_id}/attack/state/", (asked) => attackStateOf(Number(asked.params.round_id), step), { variant }),
    reply("get", "/api/rounds/{round_id}/defence/state/", (asked) => defenceStateOf(Number(asked.params.round_id), step), { variant }),
    reply("get", "/api/rounds/{round_id}/events/", (asked) => eventPage(step, asked.query), { variant }),
    reply("get", "/api/rounds/{round_id}/score/", () => scoreOf(step), { variant }),
    reply("get", "/api/rounds/{round_id}/defence/ids/rules/versions/", () => versionsOf(step, "ids"), { variant }),
    reply("get", "/api/rounds/{round_id}/defence/waf/versions/", () => versionsOf(step, "waf"), { variant }),
  ];
}

export const fixtures: Fixture[] = SEQUENCE_SEATS.flatMap((seat) => SEQUENCE_STEPS.map((step) => stepFixtures(seat, step))).flat();
