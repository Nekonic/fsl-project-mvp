import { minutesFromNow, refuse, reply } from "../fixture";

export const problems = [
  { id: 7, wargame: "w1", side: "both", title: "First wargame", summary: "Placeholder summary for the first match", matchups: ["def_vs_bot", "atk_vs_bot"], bot_steps: ["1", "2", "3"], time_limit_s: 1800, sets_rule_engine: false },
  { id: 8, wargame: "w2", side: "both", title: "Second wargame", summary: "Placeholder summary for the second match", matchups: ["def_vs_bot"], bot_steps: ["1", "2"], time_limit_s: 1800, sets_rule_engine: false },
  { id: 9, wargame: "w1", side: "defence", title: "Defended problem", summary: "Placeholder summary for a defended problem", matchups: ["def_vs_bot"], bot_steps: ["1", "2", "3"], time_limit_s: 1800, sets_rule_engine: false },
  { id: 10, wargame: "w1", side: "attack", title: "Attacked problem", summary: "Placeholder summary for an attacked problem", matchups: ["atk_vs_bot"], bot_steps: ["1", "2", "3"], time_limit_s: 1200, sets_rule_engine: false },
];

const human = (side: "attack" | "defence", username: string | null) => ({ side, client: "human" as const, username, bot_name: "", step: "", bot_run: null, left_of_round_s: null });
const bot = (side: "attack" | "defence", name: string) => ({ side, client: "bot" as const, username: null, bot_name: name, step: "", bot_run: null, left_of_round_s: null });

const mine = [
  { round: 41, wargame: "w1", problem: null, problem_title: null, matchup: "pvp", phase: "running" as const, ending: false, starting_since: null, players: [human("attack", "learner-two"), human("defence", "learner-one")] },
  { round: 40, wargame: "w1", problem: 7, problem_title: "First wargame", matchup: "def_vs_bot", phase: "ended" as const, ending: false, starting_since: null, players: [bot("attack", "claude-code"), human("defence", "learner-one")] },
];

const joinable = [
  { round: 42, wargame: "w1", problem: null, problem_title: null, matchup: "pvp", phase: "created" as const, ending: false, starting_since: null, players: [human("attack", "learner-three"), human("defence", null)] },
];

export const fixtures = [
  reply("get", "/api/wargames/", [{ id: "w1", name: "커뮤니티 게시판", lead: "Django, MySQL", about: "회원들이 글을 읽고 검색하고 댓글을 다는 동네 커뮤니티 게시판입니다. Django와 MySQL로 만들었습니다.", host: "w1.range.fsl.aps.or.kr", customers: true }, { id: "w2", name: "기업 사이트", lead: "WordPress, MySQL", about: "WordPress로 운영하는 기업 사이트입니다. 회원가입, 개인정보 동의, 외부 기고 접수 기능을 플러그인으로 붙여 씁니다.", host: "w2.range.fsl.aps.or.kr", customers: true }]),
  reply("get", "/api/problems/", problems),
  reply("get", "/api/problems/", [], { variant: "empty-home" }),
  reply("get", "/api/rounds/", (asked) => {
    if (asked.query.get("state") === "joinable") return joinable;
    if (asked.query.get("state") === "open") return mine.filter((line) => line.phase !== "ended");
    return mine;
  }),
  reply("get", "/api/rounds/", [], { variant: "empty-home" }),
  reply("get", "/api/rounds/", (asked) => (asked.query.get("state") === "joinable" ? [] : [{ ...mine[0]!, phase: "starting" as const }]), { variant: "r36-waiting" }),
  reply("get", "/api/allocations/", [{ allocation: 6, wargame: "w2", slot: 4, ready: true, objective_fallen: false, opened: "2026-01-01T00:00:00Z", closed_reason: "", expires_at: minutesFromNow(40), closed: null, ended_rounds: 2, rounds: [] }], { variant: "held-range" }),
  reply("get", "/api/allocations/", [{
    allocation: 957, wargame: "w1", slot: 4, ready: true, objective_fallen: false, opened: "2026-01-01T00:00:00Z", closed_reason: "", expires_at: minutesFromNow(40), closed: null, ended_rounds: 1,
    rounds: [{ round: 995, wargame: "w1", problem: null, problem_title: null, matchup: "pvp", phase: "running" as const, ending: false, starting_since: null, players: [] }],
  }], { variant: "r32-held" }),
  refuse("post", "/api/allocations/", 409, [{ path: "", code: "range_held", params: { allocation: 957 } }], { variant: "r32-held" }),
  reply("post", "/api/allocations/", (asked) => ({
    allocation: 7, wargame: asked.body?.wargame ?? "w1", slot: 2, ready: false, objective_fallen: false, opened: "2026-01-01T00:00:00Z", closed_reason: "", expires_at: minutesFromNow(120), closed: null, ended_rounds: 0, rounds: [],
  }), { status: 201 }),
  refuse("post", "/api/allocations/", 400, [{ path: "wargame", code: "unknown_wargame" }], { variant: "allocation-refused" }),
  reply("post", "/api/rounds/{round_id}/players/{side}/join/", (asked) => ({ player: 90, side: asked.params.side === "attack" ? "attack" as const : "defence" as const })),
  refuse("post", "/api/rounds/{round_id}/players/{side}/join/", 409, [{ path: "", code: "player_taken" }], { variant: "player-taken" }),
];
