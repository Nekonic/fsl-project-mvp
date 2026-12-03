import type { BadgeTone } from "./Badge";
import type { IconName } from "./Icon";
import type { TileTone } from "./Tiles";

export interface TileLook {
  icon: IconName;
  tone: TileTone;
}

export const roundTileLook: TileLook = { icon: "swords", tone: "red" };

const SIDE_TILE_LOOKS: Record<string, TileLook> = {
  attack: { icon: "swords", tone: "red" },
  defence: { icon: "shield", tone: "blue" },
};

export const pvpTileLook: TileLook = { icon: "flag", tone: "red" };

export function sideTileLook(side: string): TileLook {
  return SIDE_TILE_LOOKS[side] ?? roundTileLook;
}

const PHASE_TONE: Record<string, BadgeTone> = { running: "ok", ended: "neutral" };

export function phaseTone(phase: string): BadgeTone {
  return PHASE_TONE[phase] ?? "warn";
}
