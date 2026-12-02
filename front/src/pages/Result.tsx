import { useEffect } from "preact/hooks";
import { useAction, useResource, useSession } from "../api/hooks";
import { NOT_STARTED_READ_EVERY_MS, shownPhase } from "../console/RoundHeader";
import { clock } from "../format";
import { to, type RoundAsk } from "../links";
import { Score } from "../panes/Score";
import type { Side } from "../panes/types";
import type { Schemas } from "../api/client";
import { navigate, usePlace } from "../router";
import type { PageProps } from "../routes";
import { AppPage } from "../shell/AppPage";
import { t, tFor } from "../strings";
import { Button, ConfirmButton, ErrorNotice, Hero, Notice, PageBody } from "../ui";
import { wargameName } from "../wargame";
import { closeWarningOf } from "./roundText";

const ROUND_EVENTS = ["round.ended"];

type RoundDetail = Schemas["RoundShown"];

export function viewerSide(asked: string | null, shown: RoundDetail | undefined, username: string | undefined): Side | undefined {
  if (asked === "attack" || asked === "defence") return asked;
  const seated = shown?.players.find((player) => player.client === "human" && username && player.username === username);
  return seated?.side === "attack" || seated?.side === "defence" ? seated.side : undefined;
}

export function sideIcon(side: Side | undefined): "swords" | "shield" | "score" {
  if (side === "attack") return "swords";
  return side === "defence" ? "shield" : "score";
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
  const shown = useResource("/api/rounds/{round_id}/", { params: { round_id: round } }, { refreshOn: { round, kinds: ROUND_EVENTS } });
  const problemId = shown.data?.problem;
  const problem = useResource("/api/problems/{problem_id}/", problemId ? { params: { problem_id: problemId } } : null);
  const allocationId = shown.data?.operated ? shown.data.allocation : undefined;
  const allocation = useResource("/api/allocations/{allocation_id}/", allocationId ? { params: { allocation_id: allocationId } } : null);
  const ending = Boolean(shown.data && shownPhase(shown.data, Date.now()) === "ending");
  const readAgain = shown.reload;
  useEffect(() => {
    if (!ending) return undefined;
    const timer = setInterval(readAgain, NOT_STARTED_READ_EVERY_MS);
    return () => clearInterval(timer);
  }, [ending, readAgain]);
  return { round: shown.data, problem: problem.data, allocation: allocation.data, error: shown.error, ending };
}

export function Result({ params }: PageProps) {
  const round = Number(params.round);
  const place = usePlace();
  const { round: shown, problem, allocation, error, ending } = useResultRound(round);
  const side = viewerSide(place.search.get("side"), shown, useSession().me?.user);
  const ended = shown?.phase === "ended" && !ending;
  const span = shown?.started && shown.ended ? `${clock(shown.started)}–${clock(shown.ended)}` : "";
  const title = problem?.title ?? (shown && shown.problem === null ? wargameName(shown.wargame) : undefined);
  const lead = [title, span, shown?.end_reason ? tFor("end_reason", shown.end_reason) : ""].filter(Boolean).join(" · ");
  const close = useAction("post", "/api/allocations/{allocation_id}/close/");
  const open = allocation && !allocation.closed ? allocation : undefined;
  const spent = Boolean(open?.objective_fallen);
  const giveBack = async () => {
    if (open && await close.run({ params: { allocation_id: open.allocation } })) navigate(to.home());
  };
  const nextRound = !open || !shown ? null : spent
    ? <ConfirmButton tone="primary" busy={close.busy} confirm={t("lobby.close_confirm")} warning={closeWarningOf(open.rounds)} onConfirm={() => void giveBack()}>{close.busy ? t("lobby.closing") : t("lobby.close")}</ConfirmButton>
    : <Button tone="primary" href={to.allocation(open.allocation, askAgain(shown))}>{t("result.next_round")}</Button>;

  return (
    <AppPage
      title={t("page.result")}
      crumbs={[...(title ? [{ label: title }] : []), { label: t("result.crumb") }]}
    >
      {ended && (
        <Hero
          icon={sideIcon(side)}
          title={t("round.name", { round })}
          lead={[...(lead ? [lead] : []), ...(spent ? [t(close.busy ? "lobby.closing_notice" : "result.range_spent")] : [])]}
          actions={<>
            {nextRound}
            <Button tone="ghost" href={to.debrief(round, side)}>{t("result.debrief")}</Button>
            <Button tone="ghost" href={to.home()}>{t("common.to_home")}</Button>
          </>}
        />
      )}
      <PageBody>
        {error && <ErrorNotice error={error} />}
        {close.error && <ErrorNotice error={close.error} />}
        {shown && (ending ? <Notice tone="warn">{t("result.ending")}</Notice> : <Score round={round} side={side} matchup={shown.matchup} placement="main" />)}
      </PageBody>
    </AppPage>
  );
}
