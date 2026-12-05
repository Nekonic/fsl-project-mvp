import type { BadgeTone } from "./Badge";
import type { IconName } from "./Icon";
import type { TileTone } from "./Tiles";

export interface TileLook {
  icon: IconName;
  tone: TileTone;
}

export const roundTileLook: TileLook = { icon: "swords", tone: "red" };

const attackTileLook: TileLook = { icon: "swords", tone: "red" };
const defenceTileLook: TileLook = { icon: "shield", tone: "blue" };

const SIDE_TILE_LOOKS: Record<string, TileLook> = {
  attack: attackTileLook,
  defence: defenceTileLook,
};

export const pvpTileLook: TileLook = { icon: "flag", tone: "red" };
const sandboxTileLook: TileLook = { icon: "flag", tone: "violet" };

export function sideTileLook(side: string): TileLook {
  return SIDE_TILE_LOOKS[side] ?? roundTileLook;
}

const MATCHUP_TILE_LOOKS: Record<string, TileLook> = {
  pvp: pvpTileLook,
  atk_vs_bot: attackTileLook,
  def_vs_bot: defenceTileLook,
  sandbox: sandboxTileLook,
};

export function matchupTileLook(matchup: string | null | undefined): TileLook {
  return (matchup ? MATCHUP_TILE_LOOKS[matchup] : undefined) ?? pvpTileLook;
}

const PHASE_TONE: Record<string, BadgeTone> = { running: "ok", ended: "neutral" };

export function phaseTone(phase: string): BadgeTone {
  return PHASE_TONE[phase] ?? "warn";
}
