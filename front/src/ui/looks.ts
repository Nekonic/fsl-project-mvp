import type { IconName } from "./Icon";
import type { TextTone } from "./Text";
import type { TileTone } from "./Tiles";

export interface TileLook {
  icon: IconName;
  tone: TileTone;
}

export const problemTileLook: TileLook = { icon: "swords", tone: "red" };
export const pvpTileLook: TileLook = { icon: "flag", tone: "red" };
export const agentTileLook: TileLook = { icon: "shield", tone: "blue" };

const PHASE_WORD_TONE: Record<string, TextTone | undefined> = { running: "ok", ended: undefined };

export function phaseWordTone(phase: string): TextTone | undefined {
  return phase in PHASE_WORD_TONE ? PHASE_WORD_TONE[phase] : "warn";
}
