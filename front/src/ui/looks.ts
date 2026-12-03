import type { BadgeTone } from "./Badge";

const PHASE_TONE: Record<string, BadgeTone> = { running: "ok", ended: "muted" };

export function phaseTone(phase: string): BadgeTone {
  return PHASE_TONE[phase] ?? "warn";
}
