import type { Schemas } from "./api/client";

type RoundShown = Schemas["RoundShown"];
type AllocationShown = Schemas["AllocationShown"];
type ScoreShown = Schemas["Score"];

const rounds = new Map<number, RoundShown>();
const allocations = new Map<number, AllocationShown>();
const endReasons = new Map<number, string>();
const matchups = new Map<number, string>();
const glimpses = new Map<number, RoundGlimpse>();
const scores = new Map<number, ScoreShown>();
const mistakesLeft = new Map<number, number>();
const mistakeListeners = new Set<() => void>();

export interface RoundGlimpse {
  round: number;
  phase: RoundShown["phase"];
  matchup: string;
  wargame?: string;
  ending?: boolean;
  players?: RoundShown["players"];
  allocation?: number;
  operated?: boolean;
}

function lootKey(wargame: string): string {
  return `cr.wargame.takes_loot.${wargame}`;
}

export function rememberLootTaken(wargame: string | undefined, taken: boolean | undefined): void {
  if (!wargame || taken === undefined) return;
  try {
    globalThis.localStorage?.setItem(lootKey(wargame), taken ? "1" : "0");
  } catch {
    return;
  }
}

export function rememberedLootTaken(wargame: string | undefined): boolean | undefined {
  if (!wargame) return undefined;
  try {
    const stored = globalThis.localStorage?.getItem(lootKey(wargame));
    return stored === null || stored === undefined ? undefined : stored === "1";
  } catch {
    return undefined;
  }
}

function glimpseKey(round: number): string {
  return `cr.round.glimpse.${round}`;
}

function keepGlimpse(glimpse: RoundGlimpse): void {
  try {
    const { round, phase, matchup, wargame, ending, players, allocation, operated } = glimpse;
    globalThis.localStorage?.setItem(glimpseKey(round), JSON.stringify({ round, phase, matchup, wargame, ending, players, allocation, operated }));
  } catch {
    return;
  }
}

function keptGlimpse(round: number): RoundGlimpse | undefined {
  try {
    const stored = JSON.parse(globalThis.localStorage?.getItem(glimpseKey(round)) ?? "null") as RoundGlimpse | null;
    return stored && stored.round === round ? stored : undefined;
  } catch {
    return undefined;
  }
}

export function rememberRoundLine(line: RoundGlimpse): void {
  const before = glimpses.get(line.round) ?? keptGlimpse(line.round);
  const merged = { ...before, ...line, allocation: line.allocation ?? before?.allocation, operated: line.operated ?? before?.operated };
  glimpses.set(line.round, merged);
  keepGlimpse(merged);
  rememberMatchup(line.round, line.matchup);
}

export function roundGlimpse(round: number): RoundGlimpse | undefined {
  const known = rounds.get(round) ?? glimpses.get(round);
  if (known) return known;
  const kept = keptGlimpse(round);
  if (kept) glimpses.set(round, kept);
  return kept;
}

export interface NamedObjective {
  key: string;
  name: string;
}

function objectivesKey(wargame: string): string {
  return `cr.wargame.objectives.${wargame}`;
}

const objectiveNames = new Map<string, string>();

export function rememberObjectives(wargame: string | undefined, objectives: NamedObjective[] | undefined): void {
  if (!wargame || !objectives?.length) return;
  const shown = JSON.stringify(objectives.map(({ key, name }) => ({ key, name })));
  if (objectiveNames.get(wargame) === shown) return;
  objectiveNames.set(wargame, shown);
  try {
    globalThis.localStorage?.setItem(objectivesKey(wargame), shown);
  } catch {
    return;
  }
}

export function rememberedObjectives(wargame: string | undefined): NamedObjective[] {
  if (!wargame) return [];
  try {
    const stored = objectiveNames.get(wargame) ?? globalThis.localStorage?.getItem(objectivesKey(wargame)) ?? "[]";
    const read = JSON.parse(stored) as unknown;
    return Array.isArray(read) ? read.filter((one): one is NamedObjective => typeof one?.key === "string" && typeof one?.name === "string") : [];
  } catch {
    return [];
  }
}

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
  const before = rounds.get(shown.round);
  rounds.set(shown.round, shown);
  rememberMatchup(shown.round, shown.matchup);
  if (before !== shown) keepGlimpse({ ...shown });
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

export function rememberAllocation(shown: (AllocationShown & { objectives?: NamedObjective[] }) | undefined): void {
  if (!shown) return;
  allocations.set(shown.allocation, shown);
  rememberObjectives(shown.wargame, shown.objectives);
}

export function rememberedAllocation(allocation: number | null | undefined): AllocationShown | undefined {
  return allocation ? allocations.get(allocation) : undefined;
}

export function rememberScore(round: number, score: ScoreShown | undefined): void {
  if (score) scores.set(round, score);
}

export function rememberedScore(round: number): ScoreShown | undefined {
  return scores.get(round);
}

export function hearMistakesLeft(round: number, left: number): void {
  const was = mistakesLeft.get(round);
  if (was !== undefined && was <= left) return;
  mistakesLeft.set(round, left);
  mistakeListeners.forEach((listener) => listener());
}

export function heardMistakesLeft(round: number): number | undefined {
  return mistakesLeft.get(round);
}

export function onMistakesHeard(listener: () => void): () => void {
  mistakeListeners.add(listener);
  return () => {
    mistakeListeners.delete(listener);
  };
}

export function forgetRounds(): void {
  mistakesLeft.clear();
  scores.clear();
  rounds.clear();
  allocations.clear();
  endReasons.clear();
  matchups.clear();
  glimpses.clear();
  objectiveNames.clear();
}
