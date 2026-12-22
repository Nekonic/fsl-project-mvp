import type { Schemas } from "../api/client";
import { t, tFor } from "../strings";
import { BOT_MATCHUPS, WARGAME_MATCHUPS } from "../matchups";
import { wargameName } from "../wargame";

type Problem = Schemas["LearnerProblemSummary"];

export function playsTheWargame(matchup: string | null | undefined): boolean {
  return matchup !== null && matchup !== undefined && WARGAME_MATCHUPS.some((one) => one === matchup);
}

export function botRoundProblems(problems: Problem[]): Problem[] {
  return problems.filter((problem) => problem.matchups.some((one) => BOT_MATCHUPS.some((bot) => bot === one)));
}

export function problemOrNone(line: { problem_title: string | null }): string {
  return line.problem_title ?? "";
}

export function roundTitle(line: { problem_title: string | null; wargame: string }): string {
  return line.problem_title ?? wargameName(line.wargame);
}

export interface EndedLine {
  end_reason: string;
  ended_by?: string;
  ended_by_role?: string;
}

export function endedByText(line: EndedLine): string {
  return line.ended_by ? tFor("ended_by", line.ended_by_role || "none", { name: line.ended_by }, "ended_by.none") : "";
}

export function endedReason(reason: string, endedBy: string): string {
  if (endedBy && reason === "ended_by_operator") return endedBy;
  return reason ? tFor("end_reason", reason) : endedBy;
}

export function botFailed(line: { end_reason: string } | undefined): boolean {
  return line?.end_reason === "bot_failed";
}

export function endReasonText(line: EndedLine): string {
  return endedReason(line.end_reason, endedByText(line));
}

export function closeWarningOf(rounds: { phase: string; round: number }[]): string | undefined {
  const underway = rounds.find((line) => line.phase === "running" || line.phase === "starting");
  return underway ? t("lobby.close_warning_running", { round: underway.round }) : undefined;
}
