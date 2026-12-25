import type { Schemas } from "./api/client";

export type Matchup = Schemas["MatchupEnum"];

export const MATCHUPS: Matchup[] = ["pvp", "def_vs_bot", "atk_vs_bot", "sandbox"];
