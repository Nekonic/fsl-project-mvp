import type { Schemas } from "./api/client";

type RoundShown = Schemas["RoundShown"];
type AllocationShown = Schemas["AllocationShown"];

const rounds = new Map<number, RoundShown>();
const allocations = new Map<number, AllocationShown>();
const endReasons = new Map<number, string>();
const matchups = new Map<number, string>();

function matchupKey(round: number): string {
  return `cr.round.matchup.${round}`;
}

export function rememberMatchup(round: number, matchup: string | null | undefined): void {
  if (!matchup || matchups.get(round) === matchup) return;
  matchups.set(round, matchup);
  try {
    globalThis.localStorage?.setItem(matchupKey(round), matchup);
  } catch {
    return;
  }
}

export function rememberedMatchup(round: number): string | undefined {
  const held = matchups.get(round) ?? rounds.get(round)?.matchup;
  if (held) return held;
  try {
    const stored = globalThis.localStorage?.getItem(matchupKey(round));
    if (stored) matchups.set(round, stored);
    return stored || undefined;
  } catch {
    return undefined;
  }
}

export function rememberRound(shown: RoundShown | undefined): void {
  if (!shown) return;
  rounds.set(shown.round, shown);
  rememberMatchup(shown.round, shown.matchup);
}

export function rememberedRound(round: number): RoundShown | undefined {
  return rounds.get(round);
}

export function rememberEndReason(round: number, reason: string): void {
  endReasons.set(round, reason);
}

export function rememberedEndReason(round: number): string | undefined {
  return endReasons.get(round);
}

export function rememberAllocation(shown: AllocationShown | undefined): void {
  if (shown) allocations.set(shown.allocation, shown);
}

export function rememberedAllocation(allocation: number | null | undefined): AllocationShown | undefined {
  return allocation ? allocations.get(allocation) : undefined;
}

export function forgetRounds(): void {
  rounds.clear();
  allocations.clear();
  endReasons.clear();
  matchups.clear();
}
