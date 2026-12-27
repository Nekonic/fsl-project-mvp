import { useEffect, useState } from "preact/hooks";
import { holdAllocation } from "../api/follow";
import { useAction, useEvents, useResource } from "../api/hooks";
import { to } from "../links";
import { brandLabel } from "../nav";
import { navigate } from "../router";
import type { Side } from "../panes/types";
import type { Schemas } from "../api/client";
import { t, tFor } from "../strings";
import { Button, ConfirmButton, ErrorNotice, RoundBar, Text, type RoundFact } from "../ui";
import { ELAPSED_TICK_MS } from "../elapsed";
import { useOriginSpent } from "../panes/Origins";
import { api, type ApiError } from "../api/client";
import { serverNow, useServerNow } from "../api/serverClock";
import { endedReason } from "../pages/roundText";
import { rememberAllocation, rememberEndReason, rememberLootTaken, rememberRound, rememberScore, rememberedEndReason, rememberedRound, roundGlimpse } from "../roundMemory";
import { isOver, ROUND_ENDING, useEndReasonHeard } from "./roundOver";

const FORFEIT_PATH = {
  attack: "/api/rounds/{round_id}/attack/forfeit/",
  defence: "/api/rounds/{round_id}/defence/forfeit/",
} as const;

export const ROUND_STARTING = "round.starting";
export const BOT_RUN_TOLD = "player.bot_run";
const ROUND_EVENTS = [ROUND_STARTING, "round.start_refused", "round.started", ROUND_ENDING, "round.ended", "player.joined", BOT_RUN_TOLD, "objective.lost"];

export const PAST_LIMIT_CHECK_EVERY_MS = 1_000;
export const LAST_MINUTE_MS = 60_000;

function timeLeft(endsAt: string, now: number, started?: string | null): string {
  const from = started ? Math.max(now, Date.parse(started)) : now;
  const seconds = Math.max(0, Math.ceil((Date.parse(endsAt) - from) / 1000));
  const minutes = Math.floor(seconds / 60);
  return `${String(minutes).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;
}

function inLastMinute(endsAt: string | null | undefined, now: number): boolean {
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
  useEffect(() => (roundOver ? undefined : holdAllocation(shown.data?.allocation)), [shown.data?.allocation, roundOver]);
  const now = useServerNow(shown.data?.phase === "running" && Boolean(shown.data.ends_at), PAST_LIMIT_CHECK_EVERY_MS);
  const problemRead = problem.data?.id === problemId ? problem.data : undefined;
  return { round: shown.data, problem: problemRead, problemAnswered: !problemId || problemRead !== undefined || problem.error !== undefined, error: shown.error, reload: shown.reload, now };
}

type PlayerLine = Schemas["PlayerLine"];

function playerWho(player: PlayerLine): string {
  if (player.client === "bot") return player.step ? t("lobby.player.step", { step: tFor("bot_step", player.step) }) : t("round.player_bot", { name: player.bot_name });
  return player.username ?? "";
}

function opponentFacts(players: PlayerLine[], side: Side) {
  return players.filter((player) => player.side !== side)
    .map((player) => ({ label: t("round.opponent"), value: playerWho(player), mono: player.client !== "bot" && player.username !== null }));
}

const allocationsRead = new Set<number>();

function readAllocationAhead(allocation: number | null | undefined): Promise<void> {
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
      if (state && "takes_loot" in state) rememberLootTaken(shown.wargame, state.takes_loot);
    })
    .catch(() => undefined)
    .finally(() => roundsRead.delete(round));
}

function endFact(reason: string, matchup?: string): Array<{ label: string; value: string }> {
  const said = reason ? endedReason(reason, "", matchup) : "";
  return said ? [{ label: "", value: said }] : [];
}

const pressedAt = new Map<number, number>();

export function notePressed(round: number): void {
  if (!pressedAt.has(round)) pressedAt.set(round, serverNow());
}

export function forgetPressed(round: number): void {
  pressedAt.delete(round);
}

export function forgetRoundReads(): void {
  allocationsRead.clear();
  roundsRead.clear();
  pressedAt.clear();
}

function startingSeconds(round: number, since: string | null | undefined, now: number): number {
  const from = Math.min(since ? Date.parse(since) : now, pressedAt.get(round) ?? now);
  return Math.max(0, Math.floor((now - from) / 1000));
}

export function StartingFor({ round, since }: { round: number; since?: string | null }) {
  const now = useServerNow(true, ELAPSED_TICK_MS);
  return <Text small>{t("lobby.starting_elapsed", { seconds: startingSeconds(round, since, now) })}</Text>;
}

function useResultOnceOver(round: number, side: Side, read: Schemas["RoundShown"] | undefined, known: boolean): void {
  const phase = read?.round === round ? read.phase : undefined;
  const [opened, setOpened] = useState<{ round: number; over: boolean } | undefined>(undefined);
  if (phase && opened?.round !== round) setOpened({ round, over: isOver(read, serverNow(), Boolean(rememberedEndReason(round))) });
  const go = phase !== undefined && opened?.round === round && !opened.over && known;
  useEffect(() => {
    if (go) navigate(to.result(round, side));
  }, [go, round, side]);
}

function originFacts(origin: ReturnType<typeof useOriginSpent>): RoundFact[] {
  if (origin.all) return [{ label: "", value: t("error.origins_spent"), tone: "danger" }];
  return origin.ip ? [{ label: <span class="mono">{origin.ip}</span>, value: t("origins.current_spent"), tone: "danger" }] : [];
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

function leftHeard(events: Array<{ body: Record<string, unknown> }>): number | undefined {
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

function engineFact({ round, problem, problemAnswered }: ReturnType<typeof useRound>, side: Side): { facts: RoundFact[]; answered: boolean } {
  const waiting = round?.phase === "created" || round?.phase === "starting";
  if (side !== "defence" || !waiting) return { facts: [], answered: true };
  const detectionOnly = round.problem === null || problem?.sets_rule_engine === false;
  return { facts: detectionOnly ? [{ label: "", value: t("lobby.engine_rule") }] : [], answered: problemAnswered };
}

function awaitedStart(shown: Schemas["RoundShown"] | undefined): RoundFact[] {
  const seatsFilled = shown?.players.every((player) => player.client !== "human" || player.username !== null);
  if (shown?.phase !== "created" || shown.operated || !shown.opened_by || !seatsFilled) return [];
  return [{ label: "", value: t("round.awaiting_start", { name: shown.opened_by }) }];
}

export function roundGone(error: ApiError | undefined): boolean {
  return error?.has("unknown_round") === true;
}

export function RoundHeader({ round, side, sandbox = false }: RoundHeaderProps) {
  const held = useRound(round);
  const { round: read, error, now, reload } = held;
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
  const engine = engineFact(held, sandbox ? "defence" : side);
  const origin = useOriginSpent(round, sandbox ? "attack" : side);
  const painted = Boolean(read || error) && mistakes.answered && engine.answered && origin.answered;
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
  const reason = over && !givingUp ? knownEndReason(read, round, now) : "";
  useResultOnceOver(round, side, read, !givingUp && (ended || reason !== ""));
  const phaseFacts: RoundFact[] = gone
    ? (shown ? [{ label: "", value: t(shown.phase === "created" ? "lobby.discarded" : "lobby.closed") }] : [])
    : over
      ? (reason ? endFact(reason, sandbox ? "sandbox" : undefined) : [{ label: "", value: t("phase.ending") }])
      : [];
  const actions = gone
    ? shown && <Button tone="primary" small href={to.home()}>{t("common.to_home")}</Button>
    : over
    ? (reason || ended) && <Button tone="primary" small href={to.result(round, side)}>{t("round.see_result")}</Button>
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
        brand={t(brandLabel)}
        home={to.home()}
        facts={painted ? [
          ...(shown?.players && !sandbox ? opponentFacts(shown.players, side) : []),
          ...awaitedStart(read),
          ...(read?.ends_at && phase === "running" ? [{ label: t("round.time_left"), value: timeLeft(read.ends_at, now, read.started), mono: true, tone: lastMinute ? "danger" as const : undefined }] : []),
          ...phaseFacts,
          ...(gone ? [] : [...mistakes.facts, ...engine.facts]),
          ...(phase === "running" && !gone ? originFacts(origin) : []),
        ] : []}
        actions={painted ? actions : undefined}
      />
      {forfeit.error && <ErrorNotice error={forfeit.error} />}
      {error && !(gone && shown) && <ErrorNotice error={error} />}
      {start.error && <ErrorNotice error={start.error} />}
    </>
  );
}
