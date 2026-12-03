import type { ComponentChild } from "preact";
import { useEffect } from "preact/hooks";
import { useResource } from "../api/hooks";
import type { Schemas } from "../api/client";
import { clock, count, eul, ga } from "../format";
import { to } from "../links";
import { t, tFor } from "../strings";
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
type RespondedShown = Schemas["ResponseEarned"];

interface ObjectiveLine {
  key: string;
  name: string;
  lost: boolean;
  detected: boolean;
  responded: boolean;
  responseSeconds: number | null;
  penalty: boolean;
}

export const SCORE_EVENTS = ["round.ended", "round.judged"];
export const SCORE_PENDING_READ_EVERY_MS = 10_000;

function objectiveLines(score: ScoreShown): ObjectiveLine[] {
  return [
    ...score.objectives.lost.map((objective) => ({
      key: objective.key, name: objective.name, lost: true, detected: objective.detected, responded: objective.responded,
      responseSeconds: objective.response_seconds, penalty: objective.penalty,
    })),
    ...score.objectives.kept.map((objective) => ({
      key: objective.key, name: objective.name, lost: false, detected: false, responded: false, responseSeconds: null, penalty: false,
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
  if (line.lost && line.penalty) return <Text tone="danger" strong>{objectiveLossLabel({ state: "lost", penalty: true }, "attack")}</Text>;
  return <Mark on={line.lost} tone={line.lost ? "danger" : "muted"} />;
}

function Objectives({ score }: { score: ScoreShown }) {
  const { pending } = score;
  const judged = (line: ObjectiveLine, shown: () => ComponentChild) => {
    if (!line.lost) return null;
    return pending ? <Undecided /> : shown();
  };
  const anyLost = score.objectives.lost.length > 0;
  const marks: Column<ObjectiveLine>[] = [
    { key: "detected", label: t("result.detected"), kind: "nowrap", cell: (line) => judged(line, () => (line.penalty ? <Faint /> : <Mark on={line.detected} tone="ok" />)) },
    { key: "responded", label: t("result.responded"), kind: "nowrap", cell: (line) => judged(line, () => <Mark on={line.responded} tone="ok" />) },
    {
      key: "response", label: t("result.response_time"), kind: "end",
      cell: (line) => (!line.lost ? null : pending || line.responseSeconds === null ? <Faint /> : t("result.seconds", { seconds: count(Math.round(line.responseSeconds)) })),
    },
  ];
  const columns: Column<ObjectiveLine>[] = [
    { key: "name", label: t("result.objective"), kind: "strong", cell: (line) => line.name, title: (line) => line.key },
    { key: "lost", label: t("result.achieved"), kind: "nowrap", cell: (line) => <Taken line={line} /> },
    ...(anyLost ? marks : []),
  ];
  return (
    <Task title={t("result.objectives_title")}>
      <Stack gap="sm">
        <Table columns={columns} rows={objectiveLines(score)} rowKey={(line) => line.key} empty={t("result.no_objectives")} />
        {!anyLost && score.objectives.kept.length > 0 && <Text tone="muted" small>{t("r22.result.no_loss_marks")}</Text>}
        <MarkReasons score={score} />
        {score.objectives.lost.some((objective) => objective.penalty) && <Text tone="muted" small>{t("result.penalty_unjudged")}</Text>}
      </Stack>
    </Task>
  );
}

const VERSION_TOO_EARLY = new Set(["version_before_alert", "version_before_attack"]);

type MissedWithRefusal = MissedShown & { refused_attack?: boolean | null; attacks?: number | null; attacks_refused?: number | null };

function lettingThrough(missed: MissedWithRefusal): boolean {
  return typeof missed.attacks === "number" && typeof missed.attacks_refused === "number" && missed.attacks_refused < missed.attacks;
}

function missedKey(missed: MissedWithRefusal): string {
  if (lettingThrough(missed)) return "r24.missed.version_let_through";
  return VERSION_TOO_EARLY.has(missed.why) && missed.refused_attack === false ? "r23.missed.version_not_refused" : `missed.${missed.why}`;
}

export function missedText(missed: MissedWithRefusal, objective: Pick<LostShown, "window_origins">): string {
  const [prefix, code] = splitKey(missedKey(missed));
  return tFor(prefix, code, {
    at: clock(missed.at), ip: missed.ip ?? "", version: missed.version ?? "", eul: eul(String(missed.version ?? "")), origins: (objective.window_origins ?? []).join(", "),
    by: missed.by ?? t("missed.by_either"), replayed: count(missed.attacks ?? 0), passed: count((missed.attacks ?? 0) - (missed.attacks_refused ?? 0)),
  });
}

function splitKey(key: string): [string, string] {
  const cut = key.lastIndexOf(".");
  return [key.slice(0, cut), key.slice(cut + 1)];
}

export function respondedText(responded: RespondedShown, beforeAlert = false): string {
  const version = String(responded.version ?? "");
  const ip = responded.ip ?? "";
  const at = beforeAlert ? t("r23.responded_before_alert_at", { at: clock(responded.at) }) : clock(responded.at);
  if (responded.kind === "origin_spent") return tFor("r23.responded_by.origin_spent", responded.by ?? "either", { at, ip, eul: eul(ip) });
  return tFor("responded_by", responded.kind, { at, ip, by: responded.by ?? t("missed.by_either"), version, ga: ga(version) });
}

export function unrespondedWhy(objective: Pick<LostShown, "missed" | "window_origins">): string | null {
  if (!objective.missed) return null;
  if (!objective.missed.length) return t("missed.none");
  return objective.missed.map((missed) => missedText(missed, objective)).join(" · ");
}

export function groupByWhy(lines: { name: string; why: string }[], key: "result.responded_one" | "result.unresponded_one"): { key: string; text: string }[] {
  const names = new Map<string, string[]>();
  for (const line of lines) names.set(line.why, [...(names.get(line.why) ?? []), line.name]);
  return [...names.entries()].map(([why, named]) => ({ key: why, text: t(key, { names: named.join(", "), why }) }));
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
  const responded = groupByWhy(answered.flatMap((objective) => (objective.responded && objective.responded_by
    ? [{ name: objective.name, why: respondedText(objective.responded_by, objective.responded_before_alert === true) }]
    : [])), "result.responded_one");
  const explained = groupByWhy(unanswered.flatMap((objective) => {
    const why = unrespondedWhy(objective);
    return why === null ? [] : [{ name: objective.name, why }];
  }), "result.unresponded_one");
  return (
    <>
      {detectedByLines(answered).map((line) => <Text key={line} tone="muted" small>{line}</Text>)}
      {noAction && <Text tone="muted" small>{t("result.undetected_no_action", { names: noAction })}</Text>}
      {noAlert && <Text tone="muted" small>{t("result.undetected_no_alert", { names: noAlert })}</Text>}
      {responded.map((line) => <Text key={line.key} tone="muted" small>{line.text}</Text>)}
      {explained.map((line) => <Text key={line.key} tone="muted" small>{line.text}</Text>)}
      {unexplained && <Text tone="muted" small>{t("result.unresponded", { names: unexplained })}</Text>}
    </>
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
