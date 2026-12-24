import { minutesFromNow, refuse, reply } from "../fixture";
import { COMMUNITY } from "../wargames";

const human = (side: "attack" | "defence", username: string | null) => ({ side, client: "human" as const, username, bot_name: "", step: "", bot_run: null, left_of_round_s: null });
const bot = (side: "attack" | "defence", name: string, step = "") => ({
  side, client: "bot" as const, username: null, bot_name: name, step, bot_run: step ? ("queued" as const) : null, left_of_round_s: null,
});

const waiting = { round: 43, wargame: "w1", wargame_name: COMMUNITY.name, problem: 7 as number | null, problem_title: "First wargame" as string | null, matchup: "def_vs_bot", phase: "created" as const, ending: false, starting_since: null, players: [bot("attack", "bot_step.2", "2"), human("defence", "learner-one")] };
const running = { round: 45, wargame: "w1", wargame_name: COMMUNITY.name, problem: null as number | null, problem_title: null as string | null, matchup: "pvp", phase: "running" as const, ending: false, starting_since: null, players: [human("attack", "learner-two"), human("defence", "learner-one")] };
const sandboxCreated = { round: 46, wargame: "w1", wargame_name: COMMUNITY.name, problem: null as number | null, problem_title: null as string | null, matchup: "sandbox", phase: "created" as const, ending: false, starting_since: null, players: [human("attack", "learner-two"), human("defence", "learner-two")] };
const sandboxRunning = { ...sandboxCreated, phase: "running" as const };
const finished = { round: 40, wargame: "w1", wargame_name: COMMUNITY.name, problem: null as number | null, problem_title: null as string | null, matchup: "pvp", phase: "ended" as const, ending: false, starting_since: null, players: [human("attack", "learner-two"), human("defence", null)] };

interface AllocationShape {
  ready?: boolean;
  closed?: string | null;
  closedReason?: string;
  rounds?: Array<typeof waiting | typeof finished | typeof running | typeof sandboxCreated | typeof sandboxRunning>;
}

const allocation = (id: string | undefined, shape: AllocationShape = {}) => ({
  allocation: Number(id ?? 7), wargame: "w1", wargame_name: COMMUNITY.name, wargame_shown: COMMUNITY, slot: 2, ready: shape.ready ?? true, objective_fallen: false, opened: minutesFromNow(-3),
  expires_at: minutesFromNow(110), closed: shape.closed ?? null, closed_reason: shape.closedReason ?? "", rounds: shape.rounds ?? [waiting, finished],
  ended_rounds: (shape.rounds ?? [waiting, finished]).filter((line) => line.phase === "ended").length,
  objectives: [
    { key: "board-auth-user-partial", name: "게시판 계정 일부 탈취" },
    { key: "board-auth-user-admin", name: "게시판 관리자 계정 탈취" },
    { key: "board-auth-user-full", name: "게시판 전체 계정 탈취" },
  ],
});

export const fixtures = [
  reply("get", "/api/accounts/", [{ username: "blue-one" }, { username: "learner-one" }, { username: "learner-two" }, { username: "red-one" }]),
  reply("get", "/api/allocations/{allocation_id}/", (asked) => allocation(asked.params.allocation_id)),
  reply("get", "/api/allocations/{allocation_id}/", (asked) => allocation(asked.params.allocation_id, { rounds: [finished] }), { variant: "allocation-free" }),
  reply("get", "/api/allocations/{allocation_id}/", (asked) => allocation(asked.params.allocation_id, { ready: false, rounds: [] }), { variant: "allocation-starting" }),
  reply("get", "/api/allocations/{allocation_id}/", (asked) => allocation(asked.params.allocation_id, { rounds: [running, finished] }), { variant: "allocation-running" }),
  reply("get", "/api/allocations/{allocation_id}/", (asked) => allocation(asked.params.allocation_id, { closed: minutesFromNow(-1) }), { variant: "allocation-closed" }),
  reply("get", "/api/allocations/{allocation_id}/", (asked) => allocation(asked.params.allocation_id, { ready: false, rounds: [], closed: minutesFromNow(-1), closedReason: "range_build_failed" }), { variant: "allocation-build-failed" }),
  refuse("get", "/api/allocations/{allocation_id}/", 403, [{ path: "", code: "not_operator" }], { variant: "not-operator" }),
  reply("get", "/api/allocations/{allocation_id}/", (asked) => allocation(asked.params.allocation_id, { rounds: [finished] }), { variant: "sandbox" }),
  reply("get", "/api/allocations/{allocation_id}/", (asked) => allocation(asked.params.allocation_id, { rounds: [sandboxCreated, finished] }), { variant: "sandbox-created" }),
  reply("get", "/api/allocations/{allocation_id}/", (asked) => allocation(asked.params.allocation_id, { rounds: [sandboxRunning, finished] }), { variant: "sandbox-running" }),
  reply("post", "/api/allocations/{allocation_id}/close/", { closed: minutesFromNow(0) }),
  reply("post", "/api/allocations/{allocation_id}/rounds/", (asked) => {
    const players = asked.body?.players ?? {};
    const playerOf = (side: "attack" | "defence") => {
      const ask = players[side];
      return ask?.bot ? bot(side, ask.bot.name ?? `bot_step.${ask.bot.step ?? ""}`, ask.bot.step ?? "") : human(side, ask?.username ?? null);
    };
    const made = [playerOf("attack"), playerOf("defence")];
    return {
      round: 44, players: made,
      bot_tokens: Object.fromEntries(made.filter((player) => player.client === "bot" && !player.step).map((player) => [player.side, "cr_player_placeholder_token"])),
    };
  }, { status: 201 }),
  refuse("post", "/api/allocations/{allocation_id}/rounds/", 400, [{ path: "matchup", code: "matchup_not_allowed" }], { variant: "matchup-refused" }),
  reply("post", "/api/rounds/{round_id}/start/", { phase: "starting" as const }),
  refuse("post", "/api/rounds/{round_id}/start/", 409, [{ path: "", code: "players_open" }], { variant: "players-open" }),
  refuse("post", "/api/rounds/{round_id}/start/", 409, [{ path: "", code: "objective_fallen" }], { variant: "objective-fallen" }),
  reply("post", "/api/rounds/{round_id}/end/", { ended: minutesFromNow(0), reason: "ended_by_operator" as const }),
];
