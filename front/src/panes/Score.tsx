import type { ComponentChild } from "preact";
import { useEffect, useState } from "preact/hooks";
import { settleRound } from "../api/follow";
import { useResource, type Resource } from "../api/hooks";
import { serverNow } from "../api/serverClock";
import type { Schemas } from "../api/client";
import { clock, count, responseSeconds } from "../format";
import { to } from "../links";
import { t } from "../strings";
import {
  Button, Card, ErrorNotice, Loading, Notice, Stack, Table, Task, Text, type Column, type TextTone,
} from "../ui";
import { mistakeLines } from "./Mistakes";
import { objectiveLossLabel } from "./Objectives";
import type { PaneProps, Side } from "./types";

type ScoreShown = Schemas["Score"];

export interface JudgeTime {
  judge_at?: string | null;
}
type OriginActivity = Schemas["OriginActivity"];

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
      responseSeconds: responseSeconds(objective), penalty: objective.penalty,
    })),
    ...score.objectives.kept.map((objective) => ({
      key: objective.key, name: objective.name, lost: false, detected: false, responded: false, responseSeconds: null, penalty: false,
    })),
  ];
}

function Mark({ on, tone }: { on: boolean; tone?: TextTone }) {
  return <Text tone={on ? tone : undefined} strong>{t(on ? "mark.yes" : "mark.no")}</Text>;
}

function Dash() {
  return null;
}

function responseTimeCell(line: ObjectiveLine): ComponentChild {
  if (!line.lost) return null;
  return line.responseSeconds === null ? <Dash /> : t("result.seconds", { seconds: count(line.responseSeconds) });
}

function Taken({ line }: { line: ObjectiveLine }) {
  if (!line.lost) return null;
  if (line.penalty) return <Text tone="danger" strong>{objectiveLossLabel({ state: "lost", penalty: true })}</Text>;
  return <Mark on tone="danger" />;
}

function Objectives({ score }: { score: ScoreShown }) {
  const judged = (line: ObjectiveLine, shown: () => ComponentChild) => (line.lost && !score.pending ? shown() : null);
  const marks: Column<ObjectiveLine>[] = [
    { key: "detected", label: t("result.detected"), kind: "nowrap", cell: (line) => judged(line, () => (line.penalty ? <Dash /> : <Mark on={line.detected} tone="ok" />)) },
    { key: "responded", label: t("result.responded"), kind: "nowrap", cell: (line) => judged(line, () => <Mark on={line.responded} tone="ok" />) },
    {
      key: "response", label: t("result.response_time"), kind: "end",
      cell: (line) => (score.pending ? null : responseTimeCell(line)),
    },
  ];
  const anyLost = score.objectives.lost.length > 0;
  const columns: Column<ObjectiveLine>[] = [
    { key: "name", label: t("result.objective"), kind: "strong", cell: (line) => line.name },
    { key: "lost", label: t("result.achieved"), kind: "nowrap", cell: (line) => (score.pending ? null : <Taken line={line} />) },
    ...(anyLost ? marks : []),
  ];
  return (
    <Card pad="sm">
      <div class="score-objectives">
        <Table columns={columns} rows={objectiveLines(score)} rowKey={(line) => line.key} scroll={false} />
      </div>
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
  if (!origins.length) return null;
  const limited = origins.some((origin) => (origin.limited ?? 0) > 0);
  const columns: Column<OriginActivity>[] = [
    { key: "ip", label: t("col.origin_ip"), kind: "mono", cell: (origin) => <Text tone="heading" mono>{origin.ip}</Text> },
    { key: "requests", label: t("r40.result.requests"), kind: "num", cell: (origin) => count(origin.requests) },
    { key: "alerted_requests", label: t("r52.col.alerted_requests"), kind: "num", cell: (origin) => (origin.alerted_requests === null ? "" : count(origin.alerted_requests)) },
    { key: "rule_refused", label: t("r40.result.rule_refused"), kind: "num", cell: (origin) => count(origin.rule_refused) },
    { key: "denied", label: t("r40.result.denied"), kind: "num", cell: (origin) => count(origin.denied) },
    ...(limited ? [{ key: "limited", label: t("r40.result.limited"), kind: "num" as const, cell: (origin: OriginActivity) => count(origin.limited) }] : []),
    { key: "spent", label: t("r30.score.col.spent"), kind: "end", cell: (origin) => spentText(origin) },
  ];
  return (
    <Task title={t("result.free_title")}>
      <div class="score-origins">
        <Table columns={columns} rows={origins} rowKey={(origin) => origin.ip} scroll={false} />
      </div>
    </Task>
  );
}

const MISTAKE_REQUEST_COLUMNS: Column<string>[] = [{ key: "request", label: t("result.mistake_requests"), cell: (request) => request }];

function DefenceMistakes({ score }: { score: ScoreShown }) {
  const made = score.mistakes ?? [];
  const allowed = score.mistakes_allowed;
  if (!made.length || allowed === undefined) return null;
  return (
    <Task title={t("result.mistakes_title")} side={<Text strong>{t("result.mistakes_count", { count: made.length, allowed })}</Text>}>
      <Stack gap="sm">
        {made.length >= allowed && <Text tone="danger">{t("result.mistakes_ended", { allowed })}</Text>}
        {mistakeLines(made).map(({ line, requests }) => (
          <Stack key={line} gap="sm">
            <Text>{line}</Text>
            {requests.length > 0 && <Table columns={MISTAKE_REQUEST_COLUMNS} rows={requests} rowKey={(request) => request} scroll={false} />}
          </Stack>
        ))}
      </Stack>
    </Task>
  );
}

export const JUDGE_TICK_MS = 1_000;

export function secondsToJudge(judgeAt: string | null | undefined, now: number): number | null {
  if (!judgeAt) return null;
  const at = Date.parse(judgeAt);
  if (Number.isNaN(at)) return null;
  return Math.max(0, Math.ceil((at - now) / 1000));
}

export function judgeWaitText(judgeAt: string | null | undefined, now: number): string {
  const left = secondsToJudge(judgeAt, now);
  if (left === null) return t("score.pending");
  if (left > 0) return t("r32.score.judge_in", { seconds: left });
  return t("r54.score.judging_for", { seconds: Math.max(0, Math.floor((now - Date.parse(judgeAt ?? "")) / 1000)) });
}

export function useJudgeLine(judgeAt: string | null | undefined, asked = true): string | null {
  const [, setTicks] = useState(0);
  useEffect(() => {
    if (!asked || !judgeAt) return undefined;
    const timer = setInterval(() => setTicks((was) => was + 1), JUDGE_TICK_MS);
    return () => clearInterval(timer);
  }, [judgeAt, asked]);
  if (!asked) return null;
  return secondsToJudge(judgeAt, serverNow()) === 0 ? null : judgeWaitText(judgeAt, serverNow());
}

export function JudgeWait({ judgeAt }: { judgeAt?: string | null }) {
  const [, setTicks] = useState(0);
  useEffect(() => {
    if (!judgeAt) return undefined;
    const timer = setInterval(() => setTicks((was) => was + 1), JUDGE_TICK_MS);
    return () => clearInterval(timer);
  }, [judgeAt]);
  return <div class="judge-wait"><Notice>{judgeWaitText(judgeAt, serverNow())}</Notice></div>;
}

export function judgeAtOf(...said: Array<JudgeTime | null | undefined>): string | null {
  for (const one of said) if (one?.judge_at) return one.judge_at;
  return null;
}

export function ScoreReport({ score, side, pendingShownAbove = false, judgeAt = null }: { score: ScoreShown; side?: Side; pendingShownAbove?: boolean; judgeAt?: string | null }) {
  return (
    <Stack gap="sm">
      {score.pending && !pendingShownAbove && <JudgeWait judgeAt={judgeAtOf(score as ScoreShown & JudgeTime) ?? judgeAt} />}
      <DefenceMistakes score={score} />
      <Objectives score={score} />
      <FreeActions score={score} />
    </Stack>
  );
}

export interface ScoreWaiting {
  objectives: Array<{ key: string; name: string; state?: string }>;
  mistakes: Schemas["ScoredMistake"][];
  mistakesAllowed?: number;
}

export function waitingScore(waiting: ScoreWaiting): ScoreShown {
  const lost = (objective: ScoreWaiting["objectives"][number]) => objective.state === "lost";
  return {
    pending: true,
    objectives: {
      lost: waiting.objectives.filter(lost).map(({ key, name }) => ({ key, name, detected: false, responded: false, response_seconds: null, attributed_marker: null, penalty: false })),
      kept: waiting.objectives.filter((objective) => !lost(objective)).map(({ key, name }) => ({ key, name })),
    },
    free_actions: { by_origin: [] },
    mistakes: waiting.mistakes,
    mistakes_allowed: waiting.mistakesAllowed,
  };
}

export function useScoreWaiting(round: number, side: Side | undefined): ScoreWaiting | null | undefined {
  const attack = useResource("/api/rounds/{round_id}/attack/state/", side === "attack" ? { params: { round_id: round } } : null);
  const defence = useResource("/api/rounds/{round_id}/defence/state/", side === "defence" ? { params: { round_id: round } } : null);
  const sideRead = side === "attack" ? attack : side === "defence" ? defence : undefined;
  if (sideRead && sideRead.data === undefined && sideRead.error === undefined) return undefined;
  const read: Array<{ key: string; name: string; state: string }> = (side === "attack" ? attack.data?.objectives : defence.data?.objectives) ?? [];
  const objectives = [...read.filter((one) => one.state === "lost"), ...read.filter((one) => one.state !== "lost")];
  if (!objectives.length) return null;
  const made = side === "defence" ? defence.data?.mistakes?.made ?? [] : [];
  return {
    objectives,
    mistakes: made.map(({ kinds, engine, at, cases, addresses }) => ({ kinds, engine, at, cases: cases.map(({ case: name, title }) => ({ case: name, title })), addresses })),
    mistakesAllowed: defence.data?.mistakes?.allowed,
  };
}

export function WaitingScore({ waiting, judgeAt = null }: { waiting: ScoreWaiting | null; judgeAt?: string | null }) {
  if (!waiting) return <JudgeWait judgeAt={judgeAt} />;
  return <ScoreReport score={waitingScore(waiting)} judgeAt={judgeAt} />;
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

export const JUDGE_READ_AFTER_MS = 500;

export function useReadAtJudgeTime(pending: boolean, judgeAt: string | null | undefined, readAgain: () => void): void {
  useEffect(() => {
    if (!pending || !judgeAt) return undefined;
    const at = Date.parse(judgeAt);
    if (Number.isNaN(at)) return undefined;
    const wait = at - serverNow() + JUDGE_READ_AFTER_MS;
    if (wait <= 0) return undefined;
    const timer = setTimeout(readAgain, wait);
    return () => clearTimeout(timer);
  }, [pending, judgeAt, readAgain]);
}

export type ScoreRead = Resource<ScoreShown>;

export function useScoreRead(round: number, asked = true): ScoreRead {
  return useResource("/api/rounds/{round_id}/score/", asked ? { params: { round_id: round } } : null, { refreshOn: { round, kinds: SCORE_EVENTS } });
}

export function scoreAnswered(score: ScoreRead, waiting: ScoreWaiting | null | undefined, over: boolean): boolean {
  if (score.data) return true;
  if (!score.error) return false;
  return !(over && score.error.has("round_running")) || waiting !== undefined;
}

export function Score({ round, side, judgeAt = null, waiting = null, over = false, read }: Pick<PaneProps, "round"> & { side?: Side; placement?: PaneProps["placement"]; judgeAt?: string | null; waiting?: ScoreWaiting | null; over?: boolean; read?: ScoreRead }) {
  const own = useScoreRead(round, read === undefined);
  const score = read ?? own;
  useReadAgainWhilePending(score.data?.pending === true, score.reload);
  useReadAtJudgeTime(score.data?.pending === true, judgeAt, score.reload);
  useSettledWhenJudged(round, score.data !== undefined && score.data.pending === false);
  if (over && !score.data && !score.error) return <WaitingScore waiting={waiting} judgeAt={judgeAt} />;
  if (over && !score.data && score.error?.has("round_running")) return <WaitingScore waiting={waiting} judgeAt={judgeAt} />;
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
  if (!score.data) return judgeAt ? <JudgeWait judgeAt={judgeAt} /> : <Loading>{t("common.loading")}</Loading>;
  return <ScoreReport score={score.data} side={side} judgeAt={judgeAt} />;
}
