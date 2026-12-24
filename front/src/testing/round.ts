import { json, serve, type Served } from "./serve";

export const ROUND = 7;

export interface ServedRound extends Served {
  round: Record<string, unknown>;
  state: Record<string, unknown>;
}

export function human(side: "attack" | "defence", username: string | null) {
  return { side, client: "human", username, bot_name: "", step: "", bot_run: null, left_of_round_s: null };
}

export function secondsFromNow(seconds: number): string {
  return new Date(Date.now() + seconds * 1000).toISOString();
}

export function serveRound(given: Partial<ServedRound> = {}): ServedRound {
  const round: Record<string, unknown> = {
    round: ROUND, allocation: 970, wargame: "w1", problem: null, matchup: "pvp", phase: "running", ending: false, starting_since: null,
    players: [human("attack", "red-player"), human("defence", "blue-player")], started: "2026-01-01T00:00:00Z", ends_at: secondsFromNow(600), ended: null,
    end_reason: "", ended_by: "", ended_by_role: "", operated: true, opened_by: "red-player", judge_at: null, ...given.round,
  };
  const state: Record<string, unknown> = {
    brief: { title: "Problem title", summary: "Problem summary", body: "Problem body" }, target: { public_url: "https://w1.range.fsl.aps.or.kr/", hosts: ["w1.range.fsl.aps.or.kr"] },
    objectives: [{ key: "a", name: "Objective A", state: "kept", penalty: false }], origins: [], remaining: { origin: null, left: 3, total: 3, spent: [] }, takes_loot: true,
    ids: { version: 1 }, waf: { version: 1 }, alerts_total: 0, mistakes: { counted: true, allowed: 3, left: 3, made: [] }, ...given.state,
  };
  const sideState = () => json({ round: ROUND, matchup: round.matchup, phase: round.phase, ends_at: round.ends_at, end_reason: round.end_reason, ...state });
  const served = serve({
    "GET ": () => json(round),
    "GET attack/state/": sideState,
    "GET defence/state/": sideState,
    "GET events/": () => json({ events: [], next: 0 }),
    ...given.answers,
  }, `/api/rounds/${ROUND}/`);
  return Object.assign(served, { round, state });
}
