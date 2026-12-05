import type { BadgeTone } from "./Badge";
import type { IconName } from "./Icon";
import type { TextTone } from "./Text";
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

export function sideTileLook(side: string): TileLook {
  return SIDE_TILE_LOOKS[side] ?? roundTileLook;
}

const PHASE_TONE: Record<string, BadgeTone> = { running: "ok", ended: "neutral" };

export function phaseTone(phase: string): BadgeTone {
  return PHASE_TONE[phase] ?? "warn";
}

const PHASE_WORD_TONE: Record<string, TextTone | undefined> = { running: "ok", ended: undefined };

export function phaseWordTone(phase: string): TextTone | undefined {
  return phase in PHASE_WORD_TONE ? PHASE_WORD_TONE[phase] : "warn";
}
