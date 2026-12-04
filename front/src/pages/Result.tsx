import { useEffect } from "preact/hooks";
import { useAction, useResource, useSession } from "../api/hooks";
import { NOT_STARTED_READ_EVERY_MS, knownEndReason, shownPhase } from "../console/RoundHeader";
import { to, type RoundAsk } from "../links";
import { Score, WaitingScore, judgeAtOf, useScoreWaiting, type JudgeTime } from "../panes/Score";
import type { Side } from "../panes/types";
import type { Schemas } from "../api/client";
import { navigate, usePlace } from "../router";
import type { PageProps } from "../routes";
import { AppPage } from "../shell/AppPage";
import { t } from "../strings";
import { Button, ConfirmButton, ErrorNotice, Hero, Loading, PageBody, matchupTileLook, type Crumb } from "../ui";
import { closeWarningOf, endReasonText } from "./roundText";
import { rememberAllocation, rememberRound, rememberedAllocation, rememberedEndReason, rememberedRound } from "../roundMemory";

const ROUND_EVENTS = ["round.ended"];

type RoundDetail = Schemas["RoundShown"];

export function viewerSide(asked: string | null, shown: RoundDetail | undefined, username: string | undefined): Side | undefined {
  if (asked === "attack" || asked === "defence") return asked;
  const seated = shown?.players.find((player) => player.client === "human" && username && player.username === username);
  return seated?.side === "attack" || seated?.side === "defence" ? seated.side : undefined;
}

export function endReasonOfResult(shown: RoundDetail, round: number): string {
  return endReasonText(shown) || endReasonText({ end_reason: knownEndReason(shown, round, Date.now()) });
}

export function rangeCrumbs(shown: { allocation?: number | null; operated?: boolean } | undefined): Crumb[] {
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

function useResultRound(round: number) {
  const read = useResource("/api/rounds/{round_id}/", { params: { round_id: round } }, { refreshOn: { round, kinds: ROUND_EVENTS } });
  rememberRound(read.data);
  const shown = read.data ?? rememberedRound(round);
  const allocationId = shown?.operated ? shown.allocation : undefined;
  const allocationRead = useResource("/api/allocations/{allocation_id}/", allocationId ? { params: { allocation_id: allocationId } } : null);
  rememberAllocation(allocationRead.data);
  const allocation = allocationRead.data ?? rememberedAllocation(allocationId);
  const forfeited = Boolean(rememberedEndReason(round));
  const ending = Boolean(shown && (shown.ending || shownPhase(shown, Date.now()) === "ending" || (shown.phase === "running" && forfeited)));
  const readAgain = read.reload;
  useEffect(() => {
    if (!ending) return undefined;
    const timer = setInterval(readAgain, NOT_STARTED_READ_EVERY_MS);
    return () => clearInterval(timer);
  }, [ending, readAgain]);
  return { round: shown, allocation, error: read.data ? undefined : read.error, ending };
}

export function Result({ params }: PageProps) {
  const round = Number(params.round);
  const place = usePlace();
  const { round: shown, allocation, error, ending } = useResultRound(round);
  const side = viewerSide(place.search.get("side"), shown, useSession().me?.user);
  const ended = shown?.phase === "ended" && !ending;
  const over = ended || ending;
  const waiting = useScoreWaiting(round, side);
  const close = useAction("post", "/api/allocations/{allocation_id}/close/");
  const open = allocation && !allocation.closed ? allocation : undefined;
  const spent = Boolean(open?.objective_fallen);
  const giveBack = async () => {
    if (open && await close.run({ params: { allocation_id: open.allocation } })) navigate(to.home(), true);
  };
  const nextRound = !open || !shown ? null : spent
    ? <ConfirmButton tone="primary" busy={close.busy} confirm={t("lobby.close_confirm")} warning={closeWarningOf(open.rounds)} onConfirm={() => void giveBack()}>{close.busy ? t("lobby.closing") : t("lobby.close")}</ConfirmButton>
    : <Button tone="primary" href={to.allocation(open.allocation, askAgain(shown))}>{t("result.next_round")}</Button>;

  return (
    <AppPage
      title={t("page.result")}
      crumbs={[...rangeCrumbs(shown), { label: t("result.crumb") }]}
    >
      {shown && (
        <Hero
          look={matchupTileLook(shown.matchup)}
          title={t("round.name", { round })}
          lead={over && endReasonOfResult(shown, round) ? [endReasonOfResult(shown, round)] : []}
          actions={<>
            {over && nextRound}
            {over && <Button tone="ghost" href={to.debrief(round, side)}>{t("result.debrief")}</Button>}
            <Button tone="ghost" href={to.home()}>{t("common.to_home")}</Button>
          </>}
        />
      )}
      <PageBody>
        {error && <ErrorNotice error={error} />}
        {close.error && <ErrorNotice error={close.error} />}
        {!shown && !error && <Loading>{t("common.loading")}</Loading>}
        {shown && (ending
          ? <WaitingScore waiting={waiting} judgeAt={judgeAtOf(shown as RoundDetail & JudgeTime)} />
          : <Score round={round} side={side} placement="main" judgeAt={judgeAtOf(shown as RoundDetail & JudgeTime)} waiting={waiting} over={ended} />)}
      </PageBody>
    </AppPage>
  );
}
