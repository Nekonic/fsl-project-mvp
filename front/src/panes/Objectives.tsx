import { useEffect } from "preact/hooks";
import { useResource } from "../api/hooks";
import { count } from "../format";
import { errorText, t, type StringKey } from "../strings";
import { useDockTitle } from "../console/dockTitle";
import { useRoundOver } from "../console/roundOver";
import { roundGlimpse } from "../roundMemory";
import { AsideCard, Badge, Badges, ErrorNotice, Loading, Pane, RowLine, Stack } from "../ui";
import type { PaneProps, Side } from "./types";

export interface ObjectiveShown {
  key: string;
  name: string;
  state: "kept" | "lost";
  seen?: boolean | null;
  penalty?: boolean;
}

export const OBJECTIVES_SETTLING_READ_EVERY_MS = 5_000;

const LABELS: Record<Side, { lost: StringKey; kept: StringKey }> = {
  attack: { lost: "objective.lost", kept: "objective.kept" },
  defence: { lost: "objective.lost.defence", kept: "objective.kept.defence" },
};

export function objectiveLossLabel(objective: Pick<ObjectiveShown, "state" | "penalty">, side: Side): string {
  if (objective.state === "lost" && objective.penalty) return t("objective.lost_by_penalty");
  return t(objective.state === "lost" ? LABELS[side].lost : LABELS[side].kept);
}

function LossBadge({ objective, side }: { objective: ObjectiveShown; side: Side }) {
  return <Badge tone={objective.state === "lost" ? "danger" : "neutral"}>{objectiveLossLabel(objective, side)}</Badge>;
}

const STATE_PATH = {
  attack: "/api/rounds/{round_id}/attack/state/",
  defence: "/api/rounds/{round_id}/defence/state/",
} as const;

const CHANGING_EVENTS = ["objective.lost", "round.started", "round.ended", "round.judged"];

const objectiveReaders = new Set<(round: number) => void>();

export function objectivesChanged(round: number): void {
  objectiveReaders.forEach((reader) => reader(round));
}

export function useObjectives(round: number, side: Side) {
  const state = useResource(STATE_PATH[side], { params: { round_id: round } }, { refreshOn: { round, kinds: CHANGING_EVENTS } });
  const { reload } = state;
  useEffect(() => {
    const reader = (changed: number) => {
      if (changed === round) reload();
    };
    objectiveReaders.add(reader);
    return () => {
      objectiveReaders.delete(reader);
    };
  }, [round, reload]);
  const objectives: ObjectiveShown[] = state.data?.objectives ?? [];
  const settling = objectives.some((objective) => objective.state === "lost" && !objective.penalty && objective.seen === null);
  useEffect(() => {
    if (!settling) return undefined;
    const timer = setInterval(reload, OBJECTIVES_SETTLING_READ_EVERY_MS);
    return () => clearInterval(timer);
  }, [settling, reload]);
  const { over } = useRoundOver(round);
  const ended = state.data?.phase === "ended" || over;
  const phase = state.data?.phase ?? roundGlimpse(round)?.phase;
  const waiting = phase === "created" || phase === "starting";
  return { objectives, ended, waiting, error: state.error, loading: state.loading && !state.data };
}

const JUDGING_EVENTS = ["round.ended", "round.judged"];
const JUDGED_READ_EVERY_MS = 10_000;

type Marks = Map<string, { detected: boolean; responded: boolean; penalty: boolean; responseSeconds: number | null }>;

function useJudgedMarks(round: number, ended: boolean): { marks: Marks | null; judging: boolean } {
  const score = useResource("/api/rounds/{round_id}/score/", ended ? { params: { round_id: round } } : null, { refreshOn: { round, kinds: JUDGING_EVENTS } });
  const judged = ended && score.data?.pending === false;
  const { reload } = score;
  useEffect(() => {
    if (!ended || judged) return undefined;
    const timer = setInterval(reload, JUDGED_READ_EVERY_MS);
    return () => clearInterval(timer);
  }, [ended, judged, reload]);
  if (!judged || !score.data) return { marks: null, judging: ended };
  return { judging: false, marks: new Map(score.data.objectives.lost.map((lost) => [lost.key, { detected: lost.detected, responded: lost.responded, penalty: lost.penalty, responseSeconds: lost.response_seconds }])) };
}

function SeenBadge({ seen }: { seen: boolean | null }) {
  if (seen === null) return null;
  return seen ? <Badge tone="info">{t("objective.seen")}</Badge> : <Badge>{t("objective.unseen")}</Badge>;
}

function MarkBadge({ label, on }: { label: StringKey; on: boolean }) {
  return <Badge tone={on ? "info" : "neutral"}>{t(label, { mark: t(on ? "mark.yes" : "mark.no") })}</Badge>;
}

export function respondedText(responded: boolean, seconds: number | null): string {
  const mark = t(responded ? "mark.yes" : "mark.no");
  if (!responded || seconds === null) return t("r24.objective.responded", { mark });
  return t("r31.objective.responded_in", { mark, seconds: count(Math.round(seconds)) });
}

function ObjectiveBadges({ objective, side, marks, ended }: { objective: ObjectiveShown; side: Side; marks: Marks | null; ended: boolean }) {
  if (ended && !marks) return null;
  const judged = objective.state === "lost" && !objective.penalty ? marks?.get(objective.key) : undefined;
  return (
    <Badges>
      <LossBadge objective={objective} side={side} />
      {judged ? (
        <>
          <MarkBadge label="r24.objective.detected" on={judged.detected} />
          <Badge tone={judged.responded ? "info" : "neutral"}>{respondedText(judged.responded, judged.responseSeconds)}</Badge>
        </>
      ) : !ended && objective.state === "lost" && !objective.penalty && objective.seen !== undefined && <SeenBadge seen={objective.seen} />}
    </Badges>
  );
}

function ObjectiveCard({ objective, side, marks, ended }: { objective: ObjectiveShown; side: Side; marks: Marks | null; ended: boolean }) {
  return (
    <AsideCard title={objective.name} lost={objective.state === "lost" && !(ended && !marks)}>
      <ObjectiveBadges objective={objective} side={side} marks={marks} ended={ended} />
    </AsideCard>
  );
}

export function Objectives({ round, side, placement }: PaneProps) {
  const { objectives, ended, waiting, error, loading } = useObjectives(round, side);
  const { marks, judging } = useJudgedMarks(round, ended);
  const body = loading ? <Loading>{t("common.loading")}</Loading> : error ? <ErrorNotice error={error} /> : null;
  useDockTitle(t("pane.objectives"), undefined, waiting || (!loading && !error && objectives.length === 0));

  if (placement === "aside") {
    return (
      <AsideCard>
        {body ?? objectives.map((objective) => (
          <RowLine key={objective.key}>
            <span>{objective.name}</span>
            {!judging && <LossBadge objective={objective} side={side} />}
          </RowLine>
        ))}
      </AsideCard>
    );
  }
  if (placement === "aside-lead") {
    return (
      <>
        {body ?? objectives.map((objective) => <ObjectiveCard key={objective.key} objective={objective} side={side} marks={marks} ended={ended} />)}
      </>
    );
  }
  return (
    <Pane title={t("pane.objectives")}>
      {body ?? (error ? errorText(error) : <Stack gap="sm">{objectives.map((objective) => <ObjectiveCard key={objective.key} objective={objective} side={side} marks={marks} ended={ended} />)}</Stack>)}
    </Pane>
  );
}
