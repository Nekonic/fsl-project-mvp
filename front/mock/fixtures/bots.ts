import { minutesFromNow, reply } from "../fixture";
import { score } from "./result";
import { COMMUNITY } from "../wargames";

const pace = (per_window: number, min_gap_s: number) => ({ per_window, window_s: 300, min_gap_s });
const play = (model: string, per_window: number, min_gap_s: number) => ({ model, family: model.split("-")[1] ?? model, pace: pace(per_window, min_gap_s) });

const steps = [
  { id: "1", label: "bot_step.1", attack: play("claude-haiku-5-5", 4, 45), defence: play("claude-haiku-5-5", 4, 45) },
  { id: "2", label: "bot_step.2", attack: play("claude-haiku-5-5", 10, 15), defence: play("claude-sonnet-5-5", 10, 15) },
  { id: "3", label: "bot_step.3", attack: play("claude-haiku-5-5", 30, 3), defence: play("claude-opus-5-5", 30, 3) },
];

const recordLine = (record: number, round: number) => ({
  record, round_number: round, wargame: "w1", wargame_name: COMMUNITY.name, problem: 7, problem_title: "First wargame", matchup: "def_vs_bot", steps: { attack: "2" }, started: minutesFromNow(-90 - record),
  ended: minutesFromNow(-60 - record), end_reason: record % 2 === 0 ? "forfeit_attack" : "time_limit", ended_by: "", ended_by_role: "" as const, incomplete: false,
  attack_player: null, defence_player: "learner-two",
});

export const fixtures = [
  reply("get", "/api/bot-steps/", steps),
  reply("get", "/api/records/", [recordLine(12, 40), recordLine(11, 38)]),
  reply("get", "/api/records/", [], { variant: "records-empty" }),
  reply("get", "/api/records/", (asked) => {
    const offset = Number(asked.query.get("offset") ?? 0);
    const limit = Number(asked.query.get("limit") ?? 200);
    return Array.from({ length: 120 }, (_, at) => recordLine(200 - at, 300 - at)).slice(offset, offset + limit);
  }, { variant: "records-many" }),
  reply("get", "/api/records/{record_id}/", (asked) => ({
    ...recordLine(Number(asked.params.record_id), 40), score, bot: {},
  })),
];
