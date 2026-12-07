import { useEffect, useState } from "preact/hooks";
import { followUntilStarted, holdAllocation } from "../api/follow";
import { useAction, useEvents, useResource, useSession } from "../api/hooks";
import { to } from "../links";
import { navigate } from "../router";
import type { Side } from "../panes/types";
import type { Schemas } from "../api/client";
import { t, tFor } from "../strings";
import { Button, ConfirmButton, ErrorNotice, RoundBar, Text, type RoundFact } from "../ui";
import { ELAPSED_TICK_MS } from "../elapsed";
import { useOriginsSpent } from "../panes/Origins";
import { api, type ApiError } from "../api/client";
import { serverNow, useServerNow } from "../api/serverClock";
import { endedReason } from "../pages/roundText";
import { rememberAllocation, rememberEndReason, rememberLootTaken, rememberObjectives, rememberRound, rememberScore, rememberedEndReason, rememberedRound, roundGlimpse } from "../roundMemory";
import { ROUND_ENDING, useEndReasonHeard } from "./roundOver";

const FORFEIT_PATH = {
  attack: "/api/rounds/{round_id}/attack/forfeit/",
  defence: "/api/rounds/{round_id}/defence/forfeit/",
} as const;

export const ROUND_STARTING = "round.starting";
const ROUND_EVENTS = [ROUND_STARTING, "round.started", ROUND_ENDING, "round.ended", "player.joined", "objective.lost"];
const BOT_RUN_UNSETTLED = new Set(["queued", "running"]);
export const BOT_RUN_READ_EVERY_MS = 15_000;
export const NOT_STARTED_READ_EVERY_MS = 5_000;
const NOT_STARTED = new Set(["created", "starting"]);

export const PAST_LIMIT_CHECK_EVERY_MS = 1_000;
export const LAST_MINUTE_MS = 60_000;

export function timeLeft(endsAt: string, now: number, started?: string | null): string {
  const from = started ? Math.max(now, Date.parse(started)) : now;
  const seconds = Math.max(0, Math.ceil((Date.parse(endsAt) - from) / 1000));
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

export function useRound(round: number) {
  useEndReasonHeard(round);
  const shown = useResource("/api/rounds/{round_id}/", { params: { round_id: round } }, { refreshOn: { round, kinds: ROUND_EVENTS } });
  const problemId = shown.data?.problem;
  rememberRound(shown.data);
  const problem = useResource("/api/problems/{problem_id}/", problemId ? { params: { problem_id: problemId } } : null);
  const roundOver = shown.data?.phase === "ended";
  useEffect(() => (roundOver ? undefined : holdAllocation(round, shown.data?.allocation)), [round, shown.data?.allocation, roundOver]);
  const gone = shown.error?.has("unknown_round") === true;
  const botUnsettled = !gone && Boolean(shown.data?.players.some((player) => player.bot_run !== null && BOT_RUN_UNSETTLED.has(player.bot_run)));
  const reloadRound = shown.reload;
  useEffect(() => {
    if (!botUnsettled) return undefined;
    const timer = setInterval(reloadRound, BOT_RUN_READ_EVERY_MS);
    return () => clearInterval(timer);
  }, [botUnsettled, reloadRound]);
  const now = useServerNow(shown.data?.phase === "running" && Boolean(shown.data.ends_at), PAST_LIMIT_CHECK_EVERY_MS);
  const ending = Boolean(shown.data && (shown.data.ending || shownPhase(shown.data, now) === "ending"));
  const notStarted = !gone && Boolean(shown.data && (NOT_STARTED.has(shown.data.phase) || ending));
  const beforeStart = !gone && Boolean(shown.data && NOT_STARTED.has(shown.data.phase));
  useEffect(() => (beforeStart ? followUntilStarted(round) : undefined), [beforeStart, round]);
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

export function otherSideOf(side: Side): Side {
  return side === "attack" ? "defence" : "attack";
}

export function holdsOtherSeat(players: PlayerLine[] | undefined, side: Side, username: string | undefined): boolean {
  const other = otherSideOf(side);
  return Boolean(username) && (players ?? []).some((player) => player.side === other && player.client === "human" && player.username === username);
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

export function readScoreAhead(round: number): Promise<void> {
  return api.get("/api/rounds/{round_id}/score/", { params: { round_id: round } })
    .then((score) => rememberScore(round, score))
    .catch(() => undefined);
}

const roundsRead = new Set<number>();

const SIDE_STATE_PATH = {
  attack: "/api/rounds/{round_id}/attack/state/",
  defence: "/api/rounds/{round_id}/defence/state/",
} as const;

export function readRoundAhead(round: number, again = false, side?: Side): Promise<void> {
  if ((!again && rememberedRound(round)) || roundsRead.has(round)) return Promise.resolve();
  roundsRead.add(round);
  const sideState = side
    ? api.get(SIDE_STATE_PATH[side], { params: { round_id: round } }).catch(() => undefined)
    : Promise.resolve(undefined);
  return api.get("/api/rounds/{round_id}/", { params: { round_id: round } })
    .then(async (shown) => {
      rememberRound(shown);
      const state = await sideState;
      rememberObjectives(shown.wargame, state?.objectives);
      if (state && "takes_loot" in state) rememberLootTaken(shown.wargame, state.takes_loot);
    })
    .catch(() => undefined)
    .finally(() => roundsRead.delete(round));
}

export function endFact(reason: string): Array<{ label: string; value: string }> {
  const said = reason ? endedReason(reason, "") : "";
  return said ? [{ label: "", value: said }] : [];
}

export function startingSeconds(since: string | number, now: number): number {
  const from = typeof since === "number" ? since : Date.parse(since);
  return Math.max(0, Math.floor((now - from) / 1000));
}

const pressedAt = new Map<number, number>();
const mostShown = new Map<number, number>();

export function notePressed(round: number): void {
  if (!pressedAt.has(round)) pressedAt.set(round, serverNow());
}

export function forgetPressed(round: number): void {
  pressedAt.delete(round);
  mostShown.delete(round);
}

export function startingFrom(round: number, since?: string | null): number | null {
  const told = since ? Date.parse(since) : Number.NaN;
  const known = [told, pressedAt.get(round) ?? Number.NaN].filter((value) => !Number.isNaN(value));
  return known.length ? Math.min(...known) : null;
}

export function shownStartingSeconds(round: number, since: string | null | undefined, now: number): number {
  const from = startingFrom(round, since);
  const counted = from === null ? 0 : startingSeconds(from, now);
  const shown = Math.max(counted, mostShown.get(round) ?? 0);
  mostShown.set(round, shown);
  return shown;
}

export function StartingFor({ round, since }: { round: number; since?: string | null }) {
  const now = useServerNow(true, ELAPSED_TICK_MS);
  return <Text small>{t("lobby.starting_elapsed", { seconds: shownStartingSeconds(round, since, now) })}</Text>;
}

export interface RoundHeaderProps {
  round: number;
  side: Side;
  sandbox?: boolean;
}

export function knownEndReason(shown: Pick<Schemas["RoundShown"], "phase" | "ends_at" | "end_reason"> | undefined, round: number, now: number): string {
  const said = shown?.end_reason || rememberedEndReason(round) || "";
  if (said) return said;
  return shown?.phase === "running" && shown.ends_at && Date.parse(shown.ends_at) <= now ? "time_limit" : "";
}

const MISTAKE_EVENTS = ["defence.mistake", "round.ended"];

const MISTAKE_HEARD = ["defence.mistake"];

export function leftHeard(events: Array<{ body: Record<string, unknown> }>): number | undefined {
  const lefts = events.map((event) => event.body.left).filter((left): left is number => typeof left === "number");
  return lefts.length ? Math.min(...lefts) : undefined;
}

function useMistakesFact(round: number, side: Side): { facts: RoundFact[]; answered: boolean } {
  const state = useResource("/api/rounds/{round_id}/defence/state/", side === "defence" ? { params: { round_id: round } } : null, { refreshOn: { round, kinds: MISTAKE_EVENTS } });
  const [heardFor, setHeard] = useState<{ round: number; left: number } | undefined>(undefined);
  useEvents(side === "defence" ? round : null, MISTAKE_HEARD, (events) => {
    const left = leftHeard(events);
    if (left !== undefined) setHeard((was) => ({ round, left: was?.round === round ? Math.min(was.left, left) : left }));
  });
  const heard = heardFor?.round === round ? heardFor.left : undefined;
  const answered = side !== "defence" || state.data !== undefined || state.error !== undefined;
  const mistakes = state.data?.mistakes;
  if (side !== "defence" || !mistakes?.counted) return { facts: [], answered };
  const left = heard === undefined ? mistakes.left : Math.min(mistakes.left, heard);
  return { facts: [{ label: "", value: t("mistakes.left", { left, allowed: mistakes.allowed }), tone: left <= 1 ? "danger" : undefined }], answered };
}

export function roundGone(error: ApiError | undefined): boolean {
  return error?.has("unknown_round") === true;
}

export function RoundHeader({ round, side, sandbox = false }: RoundHeaderProps) {
  const { round: read, error, now, reload } = useRound(round);
  const username = useSession().me?.user;
  const shown = read ?? roundGlimpse(round);
  const forfeit = useAction("post", FORFEIT_PATH[side]);
  const start = useAction("post", "/api/rounds/{round_id}/start/");
  const [startAsked, setStartAsked] = useState(false);
  const [givingUp, setGivingUp] = useState(false);
  const startRound = async () => {
    setStartAsked(true);
    notePressed(round);
    const started = await start.run({ params: { round_id: round } });
    if (!started) {
      setStartAsked(false);
      forgetPressed(round);
    }
    reload();
  };
  const ended = shown?.phase === "ended";
  const phase = read ? shownPhase(read, now) : shown?.ending && shown.phase === "running" ? "ending" : shown?.phase;
  const mistakes = useMistakesFact(round, sandbox ? "defence" : side);
  const origins = useOriginsSpent(round, sandbox ? "attack" : side);
  const painted = Boolean(read || error) && mistakes.answered && origins.answered;
  const lastMinute = (sandbox || side === "attack") && phase === "running" && inLastMinute(read?.ends_at, now);

  const over = ended || phase === "ending" || givingUp;
  const operated = shown?.operated === true;
  const allocation = shown?.allocation;
  useEffect(() => {
    if (over && operated) void readAllocationAhead(allocation);
  }, [over, operated, allocation]);

  const giveUp = async () => {
    setGivingUp(true);
    if (operated) void readAllocationAhead(allocation);
    if (await forfeit.run({ params: { round_id: round } })) {
      rememberEndReason(round, `forfeit_${side}`);
      void readScoreAhead(round);
      navigate(to.result(round, side));
      return;
    }
    setGivingUp(false);
  };

  const gone = roundGone(error);
  const both = holdsOtherSeat(shown?.players, side, username);
  const otherSide = otherSideOf(side);
  const switchConsole = both && !gone && !sandbox
    ? <Button tone="ghost" small href={to.player(round, otherSide)}>{t(otherSide === "attack" ? "page.attack" : "page.defence")}</Button>
    : null;
  const reason = over && !givingUp ? knownEndReason(read, round, now) : "";
  const phaseFacts: RoundFact[] = gone
    ? (shown ? [{ label: "", value: t("lobby.closed") }] : [])
    : over
      ? (reason ? endFact(reason) : [{ label: "", value: t("phase.ending") }])
      : [];
  const actions = gone
    ? undefined
    : over
    ? reason && <Button tone="primary" small href={to.result(round, side)}>{t("round.see_result")}</Button>
    : phase === "running"
      ? (
        <ConfirmButton tone="danger" small busy={forfeit.busy} confirm={t("round.forfeit_confirm")} onConfirm={() => void giveUp()}>
          {t("round.forfeit")}
        </ConfirmButton>
      )
      : (startAsked || shown?.phase === "starting") ? <StartingFor round={round} since={read?.phase === "starting" ? read.starting_since : null} />
      : shown?.phase === "created" && operated && (
        <Button tone="primary" small onClick={() => void startRound()}>{t("lobby.start")}</Button>
      );

  return (
    <>
      <RoundBar
        side={side}
        facts={painted ? [
          ...(shown?.players && !both ? opponentFacts(shown.players, side) : []),
          ...(read?.ends_at && phase === "running" ? [{ label: t("round.time_left"), value: timeLeft(read.ends_at, now, read.started), mono: true, tone: lastMinute ? "danger" as const : undefined }] : []),
          ...phaseFacts,
          ...(gone ? [] : mistakes.facts),
          ...(origins.spent && phase === "running" && !gone ? [{ label: "", value: t("error.origins_spent"), tone: "danger" as const }] : []),
        ] : []}
        actions={painted && (switchConsole || actions) ? <>{switchConsole}{actions}</> : undefined}
      />
      {forfeit.error && <ErrorNotice error={forfeit.error} />}
      {error && !(gone && shown) && <ErrorNotice error={error} />}
      {start.error && <ErrorNotice error={start.error} />}
    </>
  );
}
