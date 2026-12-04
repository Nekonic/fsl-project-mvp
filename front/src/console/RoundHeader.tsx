import { useEffect, useState } from "preact/hooks";
import { holdAllocation } from "../api/follow";
import { useAction, useResource } from "../api/hooks";
import { to } from "../links";
import { navigate } from "../router";
import type { Side } from "../panes/types";
import type { Schemas } from "../api/client";
import { t, tFor } from "../strings";
import { Button, ConfirmButton, ErrorNotice, RoundBar, type RoundFact } from "../ui";
import { useOriginsSpent } from "../panes/Origins";
import { api } from "../api/client";
import { endedReason } from "../pages/roundText";
import { rememberAllocation, rememberEndReason, rememberObjectives, rememberRound, rememberedEndReason, rememberedRound, roundGlimpse } from "../roundMemory";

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

const roundsRead = new Set<number>();

const SIDE_STATE_PATH = {
  attack: "/api/rounds/{round_id}/attack/state/",
  defence: "/api/rounds/{round_id}/defence/state/",
} as const;

export function readRoundAhead(round: number, again = false, side?: Side): Promise<void> {
  if ((!again && rememberedRound(round)) || roundsRead.has(round)) return Promise.resolve();
  roundsRead.add(round);
  const objectives = side
    ? api.get(SIDE_STATE_PATH[side], { params: { round_id: round } }).then((state) => state.objectives).catch(() => undefined)
    : Promise.resolve(undefined);
  return api.get("/api/rounds/{round_id}/", { params: { round_id: round } })
    .then(async (shown) => {
      rememberRound(shown);
      rememberObjectives(shown.wargame, await objectives);
    })
    .catch(() => undefined)
    .finally(() => roundsRead.delete(round));
}

export function endFact(reason: string): Array<{ label: string; value: string }> {
  const said = reason ? endedReason(reason, "") : "";
  return said ? [{ label: "", value: said }] : [];
}

export interface RoundHeaderProps {
  round: number;
  side: Side;
}

export function knownEndReason(shown: Pick<Schemas["RoundShown"], "phase" | "ends_at" | "end_reason"> | undefined, round: number, now: number): string {
  const said = shown?.end_reason || rememberedEndReason(round) || "";
  if (said) return said;
  return shown?.phase === "running" && shown.ends_at && Date.parse(shown.ends_at) <= now ? "time_limit" : "";
}

const MISTAKE_EVENTS = ["defence.mistake", "round.ended"];

function useMistakesFact(round: number, side: Side): RoundFact[] {
  const state = useResource("/api/rounds/{round_id}/defence/state/", side === "defence" ? { params: { round_id: round } } : null, { refreshOn: { round, kinds: MISTAKE_EVENTS } });
  const mistakes = state.data?.mistakes;
  if (side !== "defence" || !mistakes?.counted) return [];
  return [{ label: "", value: t("mistakes.left", { left: mistakes.left, allowed: mistakes.allowed }), tone: mistakes.left <= 1 ? "danger" : undefined }];
}

export function RoundHeader({ round, side }: RoundHeaderProps) {
  const { round: read, error, now, reload } = useRound(round);
  const shown = read ?? roundGlimpse(round);
  const forfeit = useAction("post", FORFEIT_PATH[side]);
  const start = useAction("post", "/api/rounds/{round_id}/start/");
  const [startAsked, setStartAsked] = useState(false);
  const startRound = async () => {
    setStartAsked(true);
    const started = await start.run({ params: { round_id: round } });
    if (!started) setStartAsked(false);
    reload();
  };
  const ended = shown?.phase === "ended";
  const phase = read ? shownPhase(read, now) : shown?.ending && shown.phase === "running" ? "ending" : shown?.phase;
  const mistakesFact = useMistakesFact(round, side);
  const originsSpent = useOriginsSpent(round, side);
  const lastMinute = side === "attack" && phase === "running" && inLastMinute(read?.ends_at, now);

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

  const reason = over ? knownEndReason(read, round, now) : "";
  const phaseFacts: RoundFact[] = over
    ? (reason ? endFact(reason) : [{ label: "", value: t("phase.ending") }])
    : shown?.phase === "starting" || (startAsked && shown?.phase === "created")
      ? [{ label: "", value: t("phase.starting") }]
      : shown?.phase === "created" && !operated ? [{ label: "", value: t("r32.round.waiting_opponent") }] : [];
  const actions = over
    ? reason && <Button tone="primary" small href={to.result(round, side)}>{t("round.see_result")}</Button>
    : phase === "running"
      ? (
        <ConfirmButton tone="danger" small busy={forfeit.busy} confirm={t("round.forfeit_confirm")} onConfirm={() => void giveUp()}>
          {t("round.forfeit")}
        </ConfirmButton>
      )
      : shown?.phase === "created" && operated && !startAsked && (
        <Button tone="primary" small onClick={() => void startRound()}>{t("lobby.start")}</Button>
      );

  return (
    <>
      <RoundBar
        side={side}
        facts={[
          ...(shown?.players ? opponentFacts(shown.players, side) : []),
          ...(read?.ends_at && phase === "running" ? [{ label: t("round.time_left"), value: timeLeft(read.ends_at, now), mono: true, tone: lastMinute ? "danger" as const : undefined }] : []),
          ...phaseFacts,
          ...mistakesFact,
          ...(originsSpent && phase === "running" ? [{ label: "", value: t("error.origins_spent"), tone: "danger" as const }] : []),
          ...(lastMinute ? [{ label: "", value: t("round.last_minute.attack"), tone: "danger" as const }] : []),
        ]}
        actions={actions || undefined}
      />
      {forfeit.error && <ErrorNotice error={forfeit.error} />}
      {error && <ErrorNotice error={error} />}
      {start.error && <ErrorNotice error={start.error} />}
    </>
  );
}
