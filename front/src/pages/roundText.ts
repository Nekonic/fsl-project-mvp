import type { Schemas } from "../api/client";
import { t } from "../strings";
import { wargameName } from "../wargame";

type Problem = Schemas["LearnerProblemSummary"];

const BOT_MATCHUPS = ["def_vs_bot", "atk_vs_bot"];

export function botRoundProblems(problems: Problem[]): Problem[] {
  return problems.filter((problem) => problem.matchups.some((one) => BOT_MATCHUPS.includes(one)));
}

export function openableProblems(problems: Problem[], matchups: string[] | undefined): Problem[] {
  const bots = botRoundProblems(problems);
  return matchups ? bots.filter((problem) => problem.matchups.some((one) => matchups.includes(one))) : bots;
}

export function problemOrNone(line: { problem_title: string | null }): string {
  return line.problem_title ?? "—";
}

export function roundTitle(line: { problem_title: string | null; wargame: string }): string {
  return line.problem_title ?? wargameName(line.wargame);
}

export function roundUnderway(rounds: { phase: string }[]): boolean {
  return rounds.some((line) => line.phase === "running" || line.phase === "starting");
}

export function closeWarningOf(rounds: { phase: string; round: number }[]): string {
  const underway = rounds.find((line) => line.phase === "running" || line.phase === "starting");
  return underway ? t("lobby.close_warning_running", { round: underway.round }) : t("lobby.close_warning");
}
