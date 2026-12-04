import { useEffect, useState } from "preact/hooks";
import { holdAllocation } from "../api/follow";
import { useAction, useResource } from "../api/hooks";
import { to } from "../links";
import { navigate } from "../router";
import type { Side } from "../panes/types";
import type { Schemas } from "../api/client";
import { t, tFor } from "../strings";
import { Banner, Button, ConfirmButton, ErrorNotice, RoundBar } from "../ui";
import { api } from "../api/client";
import { endedReason } from "../pages/roundText";
import { rememberAllocation, rememberEndReason, rememberRound, rememberedEndReason } from "../roundMemory";

const FORFEIT_PATH = {
  attack: "/api/rounds/{round_id}/attack/forfeit/",
  defence: "/api/rounds/{round_id}/defence/forfeit/",
} as const;

const ROUND_EVENTS = ["round.started", "round.ended", "player.joined", "objective.lost"];
const BOT_RUN_UNSETTLED = new Set(["queued", "running"]);
export const BOT_RUN_READ_EVERY_MS = 15_000;
export const NOT_STARTED_READ_EVERY_MS = 5_000;
const NOT_STARTED = new Set(["created", "starting"]);

export const PAST_LIMIT_CHECK_EVERY_MS = 1_000;
export const LAST_MINUTE_MS = 60_000;

export function timeLeft(endsAt: string, now: number): string {
  const seconds = Math.max(0, Math.ceil((Date.parse(endsAt) - now) / 1000));
  const minutes = Math.floor(seconds / 60);
  return `${String(minutes).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;
}

export function inLastMinute(endsAt: string | null | undefined, now: number): boolean {
  if (!endsAt) return false;
  const left = Date.parse(endsAt) - now;
  return left > 0 && left <= LAST_MINUTE_MS;
}

export function shownPhase(round: Pick<Schemas["RoundShown"], "phase" | "ends_at" | "ending">, now: number): string {
  if (round.ending && round.phase === "running") return "ending";
  if (round.phase !== "running") return round.phase;
  return round.ends_at && Date.parse(round.ends_at) <= now ? "ending" : round.phase;
}

function useNow(ticking: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!ticking) return undefined;
    const timer = setInterval(() => setNow(Date.now()), PAST_LIMIT_CHECK_EVERY_MS);
    return () => clearInterval(timer);
  }, [ticking]);
  return now;
}

export function useRound(round: number) {
  const shown = useResource("/api/rounds/{round_id}/", { params: { round_id: round } }, { refreshOn: { round, kinds: ROUND_EVENTS } });
  const problemId = shown.data?.problem;
  rememberRound(shown.data);
  const problem = useResource("/api/problems/{problem_id}/", problemId ? { params: { problem_id: problemId } } : null);
  useEffect(() => holdAllocation(round, shown.data?.allocation), [round, shown.data?.allocation]);
  const gone = shown.error?.has("unknown_round") === true;
  const botUnsettled = !gone && Boolean(shown.data?.players.some((player) => player.bot_run !== null && BOT_RUN_UNSETTLED.has(player.bot_run)));
  const reloadRound = shown.reload;
  useEffect(() => {
    if (!botUnsettled) return undefined;
    const timer = setInterval(reloadRound, BOT_RUN_READ_EVERY_MS);
    return () => clearInterval(timer);
  }, [botUnsettled, reloadRound]);
  const now = useNow(shown.data?.phase === "running" && Boolean(shown.data.ends_at));
  const ending = Boolean(shown.data && (shown.data.ending || shownPhase(shown.data, now) === "ending"));
  const notStarted = !gone && Boolean(shown.data && (NOT_STARTED.has(shown.data.phase) || ending));
  useEffect(() => {
    if (!notStarted) return undefined;
    const timer = setInterval(reloadRound, NOT_STARTED_READ_EVERY_MS);
    return () => clearInterval(timer);
  }, [notStarted, reloadRound]);
  return { round: shown.data, problem: problem.data, error: shown.error, reload: shown.reload, now };
}

type PlayerLine = Schemas["PlayerLine"];

function playerWho(player: PlayerLine): string {
  if (player.client === "bot") return t("round.player_bot", { name: player.step ? tFor("bot_step", player.step) : player.bot_name });
  return player.username ?? "";
}

export function opponentFacts(players: PlayerLine[], side: Side) {
  return players.filter((player) => player.side !== side)
    .map((player) => ({ label: t("round.opponent"), value: playerWho(player), mono: player.client !== "bot" && player.username !== null }));
}

const allocationsRead = new Set<number>();

export function readAllocationAhead(allocation: number | null | undefined): Promise<void> {
  if (!allocation || allocationsRead.has(allocation)) return Promise.resolve();
  allocationsRead.add(allocation);
  return api.get("/api/allocations/{allocation_id}/", { params: { allocation_id: allocation } })
    .then(rememberAllocation)
    .catch(() => undefined)
    .finally(() => allocationsRead.delete(allocation));
}

export function endFact(reason: string): Array<{ label: string; value: string }> {
  const said = reason ? endedReason(reason, "") : "";
  return said ? [{ label: "", value: said }] : [];
}

export interface RoundHeaderProps {
  round: number;
  side: Side;
}

export function RoundHeader({ round, side }: RoundHeaderProps) {
  const { round: shown, error, now, reload } = useRound(round);
  const forfeit = useAction("post", FORFEIT_PATH[side]);
  const start = useAction("post", "/api/rounds/{round_id}/start/");
  const ended = shown?.phase === "ended";
  const phase = shown ? shownPhase(shown, now) : undefined;

  const over = ended || phase === "ending";
  const operated = shown?.operated === true;
  const allocation = shown?.allocation;
  useEffect(() => {
    if (over && operated) void readAllocationAhead(allocation);
  }, [over, operated, allocation]);

  const giveUp = async () => {
    const ahead = operated ? readAllocationAhead(allocation) : Promise.resolve();
    if (await forfeit.run({ params: { round_id: round } })) {
      rememberEndReason(round, `forfeit_${side}`);
      await ahead;
      navigate(to.result(round, side));
    }
  };

  return (
    <>
      <RoundBar
        side={side}
        facts={[
          ...(shown ? opponentFacts(shown.players, side) : []),
          ...(shown?.ends_at && phase === "running" ? [{ label: t("round.time_left"), value: timeLeft(shown.ends_at, now), mono: true }] : []),
          ...(over ? endFact(shown?.end_reason || rememberedEndReason(round) || "") : []),
        ]}
        actions={over ? <Button tone="primary" small href={to.result(round, side)}>{t("round.see_result")}</Button> : phase === "running" && (
          <ConfirmButton tone="danger" small busy={forfeit.busy} confirm={t("round.forfeit_confirm")} onConfirm={() => void giveUp()}>
            {t("round.forfeit")}
          </ConfirmButton>
        )}
      />
      {forfeit.error && <ErrorNotice error={forfeit.error} />}
      {error && <ErrorNotice error={error} />}
      {side === "attack" && phase === "running" && inLastMinute(shown?.ends_at, now) && (
        <Banner tone="danger" title={t("round.last_minute.attack")} />
      )}
      {start.error && <ErrorNotice error={start.error} />}
      {shown?.phase === "created" && (shown.operated
        ? <Banner title={t("round.created_banner")}
          action={<Button tone="primary" small busy={start.busy} onClick={() => void start.run({ params: { round_id: round } }).then(reload)}>{t("lobby.start")}</Button>} />
        : <Banner title={t("r32.round.waiting_opponent")} />)}
      {shown?.phase === "starting" && <Banner title={t("round.starting_banner")} />}
    </>
  );
}
