import { hasString, t, tFor } from "./strings";

export interface BotRunLine {
  bot_run: string | null;
  left_of_round_s?: number | null;
}

export function withStoppedEarly(line: { left_of_round_s?: number | null }, state: string): string {
  return typeof line.left_of_round_s === "number" ? `${state}, ${t("bot.stopped_early")}` : state;
}

export function botRunShown(botRun: string, roundPhase?: string): string {
  return botRun === "queued" && roundPhase === "running" ? "running" : botRun;
}

export function botRunText(line: BotRunLine, roundPhase?: string): string {
  return line.bot_run ? withStoppedEarly(line, tFor("bot_run", botRunShown(line.bot_run, roundPhase))) : "";
}

export function botExitText(exit: string): string {
  return hasString(`bot_exit.${exit}`) ? tFor("bot_exit", exit) : tFor("end_reason", exit, undefined, "bot_exit.crashed");
}
