import type { Schemas } from "./api/client";

export type Matchup = Schemas["MatchupEnum"];

export const WARGAME_MATCHUPS: Matchup[] = ["pvp", "sandbox"];
export const BOT_MATCHUPS: Matchup[] = ["def_vs_bot", "atk_vs_bot"];
export const MATCHUPS: Matchup[] = [...WARGAME_MATCHUPS, ...BOT_MATCHUPS];
