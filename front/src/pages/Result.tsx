import { useEffect } from "preact/hooks";
import { useKeptRecord } from "../keptRecord";
import { readAhead, useAction, useResource, useSession } from "../api/hooks";
import { serverNow } from "../api/serverClock";
import { watchRounds } from "../api/watch";
import { knownEndReason, roundGone } from "../console/RoundHeader";
import { isOver } from "../console/roundOver";
import { to, type RoundAsk } from "../links";
import { Score, judgeAtOf, scoreAnswered, useScoreRead, useScoreWaiting, type JudgeTime } from "../panes/Score";
import type { Side } from "../panes/types";
import type { Schemas } from "../api/client";
import { navigate, usePlace } from "../router";
import type { PageProps } from "../routes";
import { AppPage } from "../shell/AppPage";
import { t, tFor } from "../strings";
import { Button, ConfirmButton, ErrorNotice, Hero, Loading, Notice, PageBody, Stack, type Crumb } from "../ui";
import { botFailed, closeWarningOf, endReasonText, roundTitle } from "./roundText";
import { useSecondsWhile } from "../elapsed";
import { rememberAllocation, rememberRound, rememberedAllocation, rememberedEndReason, rememberedRound, rememberedScore } from "../roundMemory";

const ROUND_EVENTS = ["round.ended"];

type RoundDetail = Schemas["RoundShown"];

function viewerSide(asked: string | null, shown: Pick<RoundDetail, "players"> | undefined, username: string | undefined): Side | undefined {
  if (asked === "attack" || asked === "defence") return asked;
  const seated = shown?.players.find((player) => player.client === "human" && username && player.username === username);
  return seated?.side === "attack" || seated?.side === "defence" ? seated.side : undefined;
}

function defended(shown: RoundDetail | undefined, username: string | undefined): boolean {
  return Boolean(username && shown?.players.some((player) => player.side === "defence" && player.client === "human" && player.username === username));
}

export function endReasonOfResult(shown: RoundDetail, round: number): string {
  return endReasonText(shown) || endReasonText({ end_reason: knownEndReason(shown, round, serverNow()), matchup: shown.matchup });
}

function rangeCrumbs(shown: { allocation?: number | null; operated?: boolean } | undefined): Crumb[] {
  if (!shown?.allocation) return [];
  const label = t("allocation.name", { allocation: shown.allocation });
  return [shown.operated ? { label, href: to.allocation(shown.allocation) } : { label }];
}

export function askAgain(shown: RoundDetail): RoundAsk {
  const seated = (side: Side) => shown.players.find((player) => player.side === side && player.client === "human")?.username ?? undefined;
  return {
    problem: shown.problem,
    matchup: shown.matchup,
    step: shown.players.find((player) => player.step)?.step,
    attack: seated("attack"),
    defence: seated("defence"),
  };
}

export function readResultAhead(params: { round?: string }): void {
  const round = Number(params.round);
  if (!Number.isInteger(round) || round <= 0) return;
  readAhead("/api/rounds/{round_id}/", { params: { round_id: round } });
  readAhead("/api/rounds/{round_id}/score/", { params: { round_id: round } });
}

function useResultRound(round: number) {
  const read = useResource("/api/rounds/{round_id}/", { params: { round_id: round } }, { refreshOn: { round, kinds: ROUND_EVENTS } });
  rememberRound(read.data);
  const shown = read.data ?? rememberedRound(round);
  const allocationId = shown?.operated ? shown.allocation : undefined;
  const allocationRead = useResource("/api/allocations/{allocation_id}/", allocationId ? { params: { allocation_id: allocationId } } : null);
  rememberAllocation(allocationRead.data);
  const allocation = allocationRead.data ?? rememberedAllocation(allocationId);
  const forfeited = Boolean(rememberedEndReason(round));
  const ending = Boolean(shown && (shown.ending || (shown.phase !== "ended" && isOver(shown, serverNow(), forfeited))));
  const allocationAnswered = !allocationId || allocation !== undefined || allocationRead.error !== undefined;
  return { round: shown, allocation, allocationAnswered, error: read.data ? undefined : read.error, ending };
}

function NewerRound({ round }: { round: number }) {
  const username = useSession().me?.user;
  const mine = useResource("/api/rounds/", { query: { mine: true } });
  useEffect(() => watchRounds(mine.reload), [mine.reload]);
  const newer = (mine.data ?? []).filter((line) => line.round > round && line.phase !== "ended").sort((one, other) => other.round - one.round)
    .map((line) => ({ line, side: viewerSide(null, line, username) })).find(({ side }) => side);
  if (!newer?.side) return null;
  return (
    <Notice tone="info" action={<Button tone="ghost" small href={to.player(newer.line.round, newer.side)}>{t(newer.side === "attack" ? "page.attack" : "page.defence")}</Button>}>
      {t("round.name", { round: newer.line.round })} {tFor("phase", newer.line.phase)}
    </Notice>
  );
}

export function Result({ params }: PageProps) {
  const round = Number(params.round);
  const place = usePlace();
  const { round: shown, allocation, allocationAnswered, error: roundError, ending } = useResultRound(round);
  const gone = roundGone(roundError);
  const kept = useKeptRecord(round, gone);
  const error = gone && !kept.none ? kept.error : roundError;
  const username = useSession().me?.user;
  const side = viewerSide(place.search.get("side"), shown, username);
  const ended = shown?.phase === "ended" && !ending;
  const over = ended || ending;
  const waiting = useScoreWaiting(round, side);
  const read = useScoreRead(round);
  const score = read.data || read.error ? read : { ...read, data: rememberedScore(round) };
  const problem = useResource("/api/problems/{problem_id}/", shown?.problem ? { params: { problem_id: shown.problem } } : null);
  const named = !shown?.problem || Boolean(problem.data ?? problem.error);
  const painted = Boolean(shown) && named && (scoreAnswered(score, waiting, over) || (over && Boolean(waiting)));
  const close = useAction("post", "/api/allocations/{allocation_id}/close/");
  const closingFor = useSecondsWhile(close.busy);
  const open = allocation && !allocation.closed ? allocation : undefined;
  const spent = Boolean(open?.objective_fallen);
  const logsAsked = over && allocationAnswered && !allocation?.closed && defended(shown, username);
  const logs = useResource("/api/rounds/{round_id}/defence/kibana/", logsAsked ? { params: { round_id: round } } : null);
  const giveBack = async () => {
    if (open && await close.run({ params: { allocation_id: open.allocation } })) navigate(to.home(), true);
  };
  const nextRound = !open || !shown ? null : spent
    ? <ConfirmButton tone="primary" busy={close.busy} confirm={t("lobby.close_confirm")} warning={closeWarningOf(open.rounds)} onConfirm={() => void giveBack()}>{close.busy ? t("lobby.closing_elapsed", { seconds: closingFor }) : t("lobby.close")}</ConfirmButton>
    : <Button tone="primary" href={to.allocation(open.allocation, askAgain(shown))}>{t("result.next_round")}</Button>;

  return (
    <AppPage
      title={t("page.result")}
      crumbs={[...rangeCrumbs(shown), { label: t("result.crumb") }]}
    >
      {shown && painted && (
        <Hero
          title={t("round.name", { round })}
          lead={[roundTitle({ problem_title: problem.data?.title ?? null, wargame: shown.wargame }), over && endReasonOfResult(shown, round)].filter(Boolean)}
          actions={<>
            {over && allocationAnswered && nextRound}
            {logsAsked && logs.data && <Button href={to.logs(round)}>{t("result.see_logs")}</Button>}
            <Button tone="ghost" href={to.home()}>{t("common.to_home")}</Button>
          </>}
        />
      )}
      <PageBody>
        {error && <ErrorNotice error={error} />}
        {close.error && <ErrorNotice error={close.error} />}
        {!error && !painted && <Loading>{t("common.loading")}</Loading>}
        <Stack gap="sm">
          {over && shown && shown.opened_by !== username && viewerSide(null, shown, username) && <NewerRound round={round} />}
          {shown && painted && botFailed(shown) && <Notice tone="warn">{t("result.bot_failed")}</Notice>}
          {shown && painted && !botFailed(shown) && <Score round={round} side={side} judgeAt={judgeAtOf(shown as RoundDetail & JudgeTime)} waiting={waiting ?? null} over={over} read={score} />}
        </Stack>
      </PageBody>
    </AppPage>
  );
}
