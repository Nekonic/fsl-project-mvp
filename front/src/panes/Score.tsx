import type { ComponentChild } from "preact";
import { useEffect } from "preact/hooks";
import { settleRound } from "../api/follow";
import { useResource } from "../api/hooks";
import type { Schemas } from "../api/client";
import { clock, count } from "../format";
import { to } from "../links";
import { t } from "../strings";
import {
  Button, Card, ErrorNotice, Loading, Notice, Stack, Table, Task, Text, type Column, type TextTone,
} from "../ui";
import { mistakeLines } from "./Mistakes";
import { objectiveLossLabel } from "./Objectives";
import { MISTAKES_ALLOWED } from "./RuleBench";
import type { PaneProps, Side } from "./types";

type ScoreShown = Schemas["Score"];
type OriginActivity = Schemas["OriginActivity"];

interface ObjectiveLine {
  key: string;
  name: string;
  lost: boolean;
  detected: boolean;
  responded: boolean;
  responseSeconds: number | null;
  beforeAlert: boolean;
  penalty: boolean;
}

export const SCORE_EVENTS = ["round.ended", "round.judged"];
export const SCORE_PENDING_READ_EVERY_MS = 10_000;

function objectiveLines(score: ScoreShown): ObjectiveLine[] {
  return [
    ...score.objectives.lost.map((objective) => ({
      key: objective.key, name: objective.name, lost: true, detected: objective.detected, responded: objective.responded,
      responseSeconds: objective.response_seconds, beforeAlert: objective.responded && objective.responded_before_alert === true, penalty: objective.penalty,
    })),
    ...score.objectives.kept.map((objective) => ({
      key: objective.key, name: objective.name, lost: false, detected: false, responded: false, responseSeconds: null, beforeAlert: false, penalty: false,
    })),
  ];
}

function Mark({ on, tone }: { on: boolean; tone?: TextTone }) {
  return <Text tone={on ? tone : undefined} strong>{t(on ? "mark.yes" : "mark.no")}</Text>;
}

function Undecided() {
  return <Text tone="warn">{t("mark.pending")}</Text>;
}

function Dash() {
  return <Text>—</Text>;
}

function responseTimeCell(line: ObjectiveLine, pending: boolean): ComponentChild {
  if (!line.lost) return null;
  if (pending) return <Dash />;
  if (line.beforeAlert) return t("r26.result.before_first_alert");
  return line.responseSeconds === null ? <Dash /> : t("result.seconds", { seconds: count(Math.round(line.responseSeconds)) });
}

function Taken({ line }: { line: ObjectiveLine }) {
  if (line.lost && line.penalty) return <Text tone="danger" strong>{objectiveLossLabel({ state: "lost", penalty: true }, "attack")}</Text>;
  return <Mark on={line.lost} tone="danger" />;
}

function Objectives({ score }: { score: ScoreShown }) {
  const { pending } = score;
  const judged = (line: ObjectiveLine, shown: () => ComponentChild) => {
    if (!line.lost) return null;
    return pending ? <Undecided /> : shown();
  };
  const anyLost = score.objectives.lost.length > 0;
  const marks: Column<ObjectiveLine>[] = [
    { key: "detected", label: t("result.detected"), kind: "nowrap", cell: (line) => judged(line, () => (line.penalty ? <Dash /> : <Mark on={line.detected} tone="ok" />)) },
    { key: "responded", label: t("result.responded"), kind: "nowrap", cell: (line) => judged(line, () => <Mark on={line.responded} tone="ok" />) },
    {
      key: "response", label: t("result.response_time"), kind: "end",
      cell: (line) => responseTimeCell(line, pending),
    },
  ];
  const columns: Column<ObjectiveLine>[] = [
    { key: "name", label: t("result.objective"), kind: "strong", cell: (line) => line.name },
    { key: "lost", label: t("result.achieved"), kind: "nowrap", cell: (line) => <Taken line={line} /> },
    ...(anyLost ? marks : []),
  ];
  return (
    <Card>
      <Table columns={columns} rows={objectiveLines(score)} rowKey={(line) => line.key} empty={t("result.no_objectives")} />
    </Card>
  );
}

export const ATTACK_BOT_MATCHUP = "def_vs_bot";

export function spentText(origin: Pick<OriginActivity, "spent_at" | "spent_by">): string {
  if (!origin.spent_at) return "";
  const by = origin.spent_by === "player" ? t("r23.result.spent_by.player") : origin.spent_by ?? "";
  return [clock(origin.spent_at), by].filter(Boolean).join(" ");
}

function FreeActions({ score }: { score: ScoreShown }) {
  const origins = score.free_actions.by_origin;
  const anySpent = origins.some((origin) => origin.spent_at);
  const columns: Column<OriginActivity>[] = [
    { key: "ip", label: t("col.origin_ip"), kind: "mono", cell: (origin) => <Text tone="heading" mono>{origin.ip}</Text> },
    { key: "actions", label: t("result.actions"), kind: "num", cell: (origin) => count(origin.actions + (origin.cases ?? 0)) },
    { key: "alerts", label: t("col.alerts"), kind: "num", cell: (origin) => count(origin.alerts + (origin.case_alerts ?? 0)) },
    { key: "refused", label: t("result.refused_alerts"), kind: "num", cell: (origin) => count(origin.refused + (origin.case_refused ?? 0)) },
    ...(anySpent ? [{ key: "spent", label: t("origins.spent"), kind: "end" as const, cell: (origin: OriginActivity) => spentText(origin) }] : []),
  ];
  return (
    <Task title={t("result.free_title")}>
      <Table columns={columns} rows={origins} rowKey={(origin) => origin.ip} empty={t("result.no_free_actions")} />
    </Task>
  );
}

function DefenceMistakes({ score }: { score: ScoreShown }) {
  const made = score.mistakes ?? [];
  if (!made.length) return null;
  return (
    <Task title={t("result.mistakes_title")} side={<Text strong>{t("result.mistakes_count", { count: made.length, allowed: MISTAKES_ALLOWED })}</Text>}>
      <Stack gap="sm">
        {made.length >= MISTAKES_ALLOWED && <Text tone="danger">{t("result.mistakes_ended", { allowed: MISTAKES_ALLOWED })}</Text>}
        {mistakeLines(made).map((line) => <Text key={line}>{line}</Text>)}
      </Stack>
    </Task>
  );
}

export function ScoreReport({ score, side, pendingShownAbove = false }: { score: ScoreShown; side?: Side; pendingShownAbove?: boolean }) {
  return (
    <Stack gap="sm">
      {score.pending && !pendingShownAbove && <Notice tone="warn">{t("score.pending")}</Notice>}
      <DefenceMistakes score={score} />
      <Objectives score={score} />
      {score.free_actions.by_origin.length > 0 && <FreeActions score={score} />}
    </Stack>
  );
}

export function useSettledWhenJudged(round: number, judged: boolean): void {
  useEffect(() => {
    if (judged) settleRound(round);
  }, [round, judged]);
}

export function useReadAgainWhilePending(pending: boolean, readAgain: () => void): void {
  useEffect(() => {
    if (!pending) return undefined;
    const timer = setInterval(readAgain, SCORE_PENDING_READ_EVERY_MS);
    return () => clearInterval(timer);
  }, [pending, readAgain]);
}

export function Score({ round, side }: Pick<PaneProps, "round"> & { side?: Side; placement?: PaneProps["placement"] }) {
  const score = useResource("/api/rounds/{round_id}/score/", { params: { round_id: round } }, { refreshOn: { round, kinds: SCORE_EVENTS } });
  useReadAgainWhilePending(score.data?.pending === true, score.reload);
  useSettledWhenJudged(round, score.data !== undefined && score.data.pending === false);
  if (score.error?.has("round_running")) {
    return (
      <Notice
        tone="danger"
        action={side ? <Button tone="ghost" small href={to.player(round, side)}>{t(side === "attack" ? "page.attack" : "page.defence")}</Button> : undefined}
      >
        {t("error.round_running")}
      </Notice>
    );
  }
  if (score.error) return <ErrorNotice error={score.error} />;
  if (!score.data) return <Loading>{t("common.loading")}</Loading>;
  return <ScoreReport score={score.data} side={side} />;
}
