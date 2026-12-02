import type { RoundAsk } from "../links";

export function rangeAskKey(allocation: number): string {
  return `cr.range.ask.${allocation}`;
}

function storage(): Storage | undefined {
  try {
    return globalThis.localStorage;
  } catch {
    return undefined;
  }
}

export function rememberRangeAsk(allocation: number, ask: RoundAsk): void {
  const kept: RoundAsk = {};
  if (ask.problem) kept.problem = ask.problem;
  if (ask.matchup) kept.matchup = ask.matchup;
  if (!kept.problem && !kept.matchup) return;
  try {
    storage()?.setItem(rangeAskKey(allocation), JSON.stringify(kept));
  } catch {
    return;
  }
}

export function rangeAskOf(allocation: number): RoundAsk {
  try {
    const held = JSON.parse(storage()?.getItem(rangeAskKey(allocation)) ?? "null") as { problem?: unknown; matchup?: unknown } | null;
    if (!held || typeof held !== "object") return {};
    const ask: RoundAsk = {};
    if (typeof held.problem === "number" && Number.isInteger(held.problem) && held.problem > 0) ask.problem = held.problem;
    if (typeof held.matchup === "string" && held.matchup) ask.matchup = held.matchup;
    return ask;
  } catch {
    return {};
  }
}
