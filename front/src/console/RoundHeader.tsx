import { useEffect, useState } from "preact/hooks";
import { holdAllocation } from "../api/follow";
import { useAction, useResource } from "../api/hooks";
import { to } from "../links";
import { navigate } from "../router";
import type { Side } from "../panes/types";
import type { Schemas } from "../api/client";
import { t, tFor } from "../strings";
import { Badge, Banner, Button, ConfirmButton, ErrorNotice, RoundBar } from "../ui";
import { botRunText } from "../botRun";
import { clock } from "../format";
import { wargameName } from "../wargame";
import { endReasonText } from "../pages/roundText";

const FORFEIT_PATH = {
  attack: "/api/rounds/{round_id}/attack/forfeit/",
  defence: "/api/rounds/{round_id}/defence/forfeit/",
} as const;

const ROUND_EVENTS = ["round.started", "round.ended", "player.joined"];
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

const SIDE_ORDER: Side[] = ["attack", "defence"];

function playerWho(player: PlayerLine): string {
  if (player.client === "bot") {
    const who = t("round.player_bot", { name: player.step ? tFor("bot_step", player.step) : player.bot_name });
    return player.bot_run ? `${who} · ${botRunText(player)}` : who;
  }
  return player.username ?? "";
}

export function playerFacts(players: PlayerLine[]) {
  return SIDE_ORDER.flatMap((side) => players.filter((player) => player.side === side))
    .map((player) => ({ label: t(`side.${player.side}`), value: playerWho(player), mono: player.client !== "bot" && player.username !== null }));
}

export interface RoundHeaderProps {
  round: number;
  side: Side;
  target?: string;
}

export function RoundHeader({ round, side, target }: RoundHeaderProps) {
  const { round: shown, problem, error, now } = useRound(round);
  const forfeit = useAction("post", FORFEIT_PATH[side]);
  const ended = shown?.phase === "ended";
  const phase = shown ? shownPhase(shown, now) : undefined;
  const title = problem?.title ?? (shown && shown.problem === null ? wargameName(shown.wargame) : undefined);
  const what = [t("round.name", { round }), title, shown ? tFor("matchup", shown.matchup) : undefined].filter(Boolean).join(" · ");

  const giveUp = async () => {
    if (await forfeit.run({ params: { round_id: round } })) navigate(to.result(round, side));
  };

  return (
    <>
      <RoundBar
        side={side}
        sideLabel={t(side === "attack" ? "side.attack.team" : "side.defence.team")}
        what={what}
        badges={phase && <Badge tone={phase === "running" ? "ok" : "muted"}>{tFor("phase", phase)}</Badge>}
        facts={[
          ...(target ? [{ label: t("home.target"), value: target, mono: true }] : []),
          ...(shown ? playerFacts(shown.players) : []),
          ...(shown?.ends_at && phase === "running" ? [{ label: t("round.time_left"), value: timeLeft(shown.ends_at, now), mono: true }] : []),
          ...(shown?.ends_at && !ended ? [{ label: t("round.ends_at"), value: clock(shown.ends_at), mono: true }] : []),
        ]}
        actions={phase === "running" && (
          <ConfirmButton tone="danger" small busy={forfeit.busy} confirm={t("round.forfeit_confirm")} onConfirm={() => void giveUp()}>
            {t("round.forfeit")}
          </ConfirmButton>
        )}
      />
      {forfeit.error && <ErrorNotice error={forfeit.error} />}
      {error && <ErrorNotice error={error} />}
      {phase === "running" && inLastMinute(shown?.ends_at, now) && (
        <Banner tone="danger" title={t("round.last_minute")} detail={side === "attack" ? t("round.last_minute.attack") : undefined} />
      )}
      {shown?.phase === "created" && <Banner title={t("round.created_banner")} detail={t(shown.operated ? "r25.round.created_detail.opener" : "round.created_detail")} />}
      {shown?.phase === "starting" && <Banner title={t("round.starting_banner")} detail={t("round.starting_detail")} />}
      {ended && shown && (
        <Banner
          title={t("round.ended_banner")}
          detail={[shown.ended ? clock(shown.ended) : "", endReasonText(shown)].filter(Boolean).join(" · ")}
          action={<Button tone="primary" small href={to.result(round, side)}>{t("round.see_result")}</Button>}
        />
      )}
    </>
  );
}
