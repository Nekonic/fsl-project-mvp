import type { ComponentChild } from "preact";
import { useEffect } from "preact/hooks";
import { useResource } from "../api/hooks";
import type { Schemas } from "../api/client";
import { clock, count, eul } from "../format";
import { to } from "../links";
import { t, tFor, type StringKey } from "../strings";
import {
  Button, ErrorNotice, Loading, Notice, Stack, Table, Task, Text, type Column, type TextTone,
} from "../ui";
import { mistakeLines } from "./Mistakes";
import { objectiveLossLabel } from "./Objectives";
import { MISTAKES_ALLOWED } from "./RuleBench";
import type { PaneProps, Side } from "./types";

type ScoreShown = Schemas["Score"];
type OriginActivity = Schemas["OriginActivity"];
type LostShown = Schemas["LostObjective"];
type MissedShown = Schemas["MissedResponse"];

interface ObjectiveLine {
  key: string;
  name: string;
  difficulty: number;
  lost: boolean;
  detected: boolean;
  responded: boolean;
  responseSeconds: number | null;
  penalty: boolean;
}

export const SCORE_EVENTS = ["round.ended", "round.judged"];
export const SCORE_PENDING_READ_EVERY_MS = 10_000;

const RESPONDED_SHARE = 0.5;

function objectiveLines(score: ScoreShown): ObjectiveLine[] {
  return [
    ...score.objectives.lost.map((objective) => ({
      key: objective.key, name: objective.name, difficulty: objective.difficulty, lost: true, detected: objective.detected, responded: objective.responded,
      responseSeconds: objective.response_seconds, penalty: objective.penalty,
    })),
    ...score.objectives.kept.map((objective) => ({
      key: objective.key, name: objective.name, difficulty: objective.difficulty, lost: false, detected: false, responded: false, responseSeconds: null, penalty: false,
    })),
  ];
}

function Mark({ on, tone }: { on: boolean; tone: TextTone }) {
  return <Text tone={on ? tone : "muted"} strong>{t(on ? "mark.yes" : "mark.no")}</Text>;
}

function Undecided() {
  return <Text tone="warn">{t("mark.pending")}</Text>;
}

function Faint() {
  return <Text tone="faint">—</Text>;
}

function Taken({ line }: { line: ObjectiveLine }) {
  const label = objectiveLossLabel({ state: line.lost ? "lost" : "kept", penalty: line.penalty }, "attack");
  return line.lost ? <Text tone="danger" strong>{label}</Text> : <Text tone="muted">{label}</Text>;
}

function Weight({ line }: { line: ObjectiveLine }) {
  return line.responded
    ? <Text tone="ok">{t("result.weight_half", { points: count(line.difficulty * RESPONDED_SHARE) })}</Text>
    : <Text tone="danger">{t("result.weight_full", { points: count(line.difficulty) })}</Text>;
}

function Objectives({ score, side }: { score: ScoreShown; side?: Side }) {
  const { pending } = score;
  const judged = (line: ObjectiveLine, shown: () => ComponentChild) => {
    if (!line.lost) return <Faint />;
    return pending ? <Undecided /> : shown();
  };
  const columns: Column<ObjectiveLine>[] = [
    { key: "name", label: t("result.objective"), kind: "strong", cell: (line) => line.name, title: (line) => line.key },
    { key: "difficulty", label: t("result.difficulty"), kind: "num", cell: (line) => count(line.difficulty) },
    { key: "lost", label: t("result.achieved"), kind: "nowrap", cell: (line) => <Taken line={line} /> },
    { key: "detected", label: t("result.detected"), kind: "nowrap", cell: (line) => judged(line, () => (line.penalty ? <Faint /> : <Mark on={line.detected} tone="ok" />)) },
    { key: "responded", label: t("result.responded"), kind: "nowrap", cell: (line) => judged(line, () => <Mark on={line.responded} tone="ok" />) },
    { key: "weight", label: t("result.weight"), kind: "nowrap", cell: (line) => judged(line, () => <Weight line={line} />) },
    {
      key: "response", label: t("result.response_time"), kind: "num",
      cell: (line) => (pending || line.responseSeconds === null ? <Faint /> : t("result.seconds", { seconds: count(Math.round(line.responseSeconds)) })),
    },
  ];
  return (
    <Task title={t("result.objectives_title")} side={<Text strong>{t(pending ? "result.objective_points_pending" : "result.objective_points", { points: count(score.objectives.weighted) })}</Text>}>
      <Stack gap="sm">
        <Table columns={columns} rows={objectiveLines(score)} rowKey={(line) => line.key} empty={t("result.no_objectives")} />
        <MarkReasons score={score} />
        <Text tone="muted" small>{t("result.objective_points_rule")}{side ? ` ${t(side === "attack" ? "result.objective_points_rule.attack" : "result.objective_points_rule.defence")}` : ""}</Text>
        {score.objectives.lost.some((objective) => objective.penalty) && <Text tone="muted" small>{t("result.penalty_unjudged")}</Text>}
      </Stack>
    </Task>
  );
}

export function missedText(missed: MissedShown, objective: Pick<LostShown, "window_origins">): string {
  return tFor("missed", missed.why, {
    at: clock(missed.at), ip: missed.ip ?? "", version: missed.version ?? "", eul: eul(String(missed.version ?? "")), origins: (objective.window_origins ?? []).join(", "),
  });
}

export function unrespondedWhy(objective: Pick<LostShown, "missed" | "window_origins">): string | null {
  if (!objective.missed) return null;
  if (!objective.missed.length) return t("missed.none");
  return objective.missed.map((missed) => missedText(missed, objective)).join(" · ");
}

export function detectedByLines(lost: LostShown[]): string[] {
  const groups = new Map<string, { names: string[]; signature: string; rule: string | null }>();
  for (const objective of lost) {
    if (!objective.detected || !objective.detected_by) continue;
    const rule = objective.detected_by_rule ?? null;
    const key = `${rule ?? ""}\n${objective.detected_by}`;
    const group = groups.get(key) ?? { names: [], signature: objective.detected_by, rule };
    group.names.push(objective.name);
    groups.set(key, group);
  }
  return [...groups.values()].map((group) => t(group.rule ? "result.detected_by" : "result.detected_by.no_rule", {
    names: group.names.join(", "), signature: group.signature, rule: group.rule,
  }));
}

function MarkReasons({ score }: { score: ScoreShown }) {
  if (score.pending) return null;
  const undetected = score.objectives.lost.filter((objective) => !objective.penalty && !objective.detected && typeof objective.window_actions === "number");
  const names = (empty: boolean) => undetected.filter((objective) => (objective.window_actions === 0) === empty).map((objective) => objective.name).join(", ");
  const noAction = names(true);
  const noAlert = names(false);
  const answered = score.objectives.lost.filter((objective) => !objective.penalty);
  const unanswered = answered.filter((objective) => !objective.responded);
  const unexplained = unanswered.filter((objective) => unrespondedWhy(objective) === null).map((objective) => objective.name).join(", ");
  const explained = unanswered.flatMap((objective) => {
    const why = unrespondedWhy(objective);
    return why === null ? [] : [{ key: objective.key, text: t("result.unresponded_one", { name: objective.name, why }) }];
  });
  return (
    <>
      {detectedByLines(answered).map((line) => <Text key={line} tone="muted" small>{line}</Text>)}
      {noAction && <Text tone="muted" small>{t("result.undetected_no_action", { names: noAction })}</Text>}
      {noAlert && <Text tone="muted" small>{t("result.undetected_no_alert", { names: noAlert })}</Text>}
      {explained.map((line) => <Text key={line.key} tone="muted" small>{line.text}</Text>)}
      {unexplained && <Text tone="muted" small>{t("result.unresponded", { names: unexplained })}</Text>}
    </>
  );
}

export const ATTACK_BOT_MATCHUP = "def_vs_bot";

export function freeActionLeads(matchup?: string, withCaseRuns = false): StringKey[] {
  const counted: StringKey = matchup === ATTACK_BOT_MATCHUP ? "result.free_lead.bot" : "result.free_lead";
  return [counted, ...(withCaseRuns ? ["result.free_lead.cases" as const] : []), "result.free_lead.alerts"];
}

export function hasCaseRuns(origins: OriginActivity[]): boolean {
  return origins.some((origin) => origin.cases > 0);
}

function FreeActions({ score, matchup }: { score: ScoreShown; matchup?: string }) {
  const origins = score.free_actions.by_origin;
  const withCaseRuns = hasCaseRuns(origins);
  const columns: Column<OriginActivity>[] = [
    { key: "ip", label: t("col.origin_ip"), kind: "mono", cell: (origin) => <Text tone="heading" mono>{origin.ip}</Text> },
    { key: "actions", label: t("result.actions"), kind: "num", cell: (origin) => count(origin.actions) },
    { key: "alerts", label: t("col.alerts"), kind: "num", cell: (origin) => count(origin.alerts) },
    { key: "refused", label: t("result.refused_alerts"), kind: "num", cell: (origin) => count(origin.refused) },
    ...(withCaseRuns ? [
      { key: "cases", label: t("result.case_runs"), kind: "num", cell: (origin) => count(origin.cases) },
      { key: "case_alerts", label: t("result.case_alerts"), kind: "num", cell: (origin) => count(origin.case_alerts) },
      { key: "case_refused", label: t("result.case_refused"), kind: "num", cell: (origin) => count(origin.case_refused) },
    ] satisfies Column<OriginActivity>[] : []),
  ];
  return (
    <Task title={t("result.free_title")}>
      <Stack gap="sm">
        {freeActionLeads(matchup, withCaseRuns).map((key) => <Text key={key} tone="muted" small>{t(key)}</Text>)}
        <Table columns={columns} rows={origins} rowKey={(origin) => origin.ip} empty={t("result.no_free_actions")} />
      </Stack>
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

export function ScoreReport({ score, side, matchup }: { score: ScoreShown; side?: Side; matchup?: string }) {
  return (
    <Stack gap="sm">
      {score.pending && <Notice tone="warn">{t("score.pending")}</Notice>}
      <DefenceMistakes score={score} />
      <Objectives score={score} side={side} />
      <FreeActions score={score} matchup={matchup} />
    </Stack>
  );
}

export function useReadAgainWhilePending(pending: boolean, readAgain: () => void): void {
  useEffect(() => {
    if (!pending) return undefined;
    const timer = setInterval(readAgain, SCORE_PENDING_READ_EVERY_MS);
    return () => clearInterval(timer);
  }, [pending, readAgain]);
}

export function Score({ round, side, matchup }: Pick<PaneProps, "round"> & { side?: Side; matchup?: string; placement?: PaneProps["placement"] }) {
  const score = useResource("/api/rounds/{round_id}/score/", { params: { round_id: round } }, { refreshOn: { round, kinds: SCORE_EVENTS } });
  useReadAgainWhilePending(score.data?.pending === true, score.reload);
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
  return <ScoreReport score={score.data} side={side} matchup={matchup} />;
}
