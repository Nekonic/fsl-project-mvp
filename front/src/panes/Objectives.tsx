import { useEffect } from "preact/hooks";
import { useResource } from "../api/hooks";
import { errorText, t, type StringKey } from "../strings";
import { useDockTitle } from "../console/dockTitle";
import { AsideCard, Badge, Badges, ErrorNotice, Loading, Pane, RowLine, Stack } from "../ui";
import { DefenceSpentOrigins } from "./SpentOrigins";
import type { PaneProps, Side } from "./types";

export interface ObjectiveShown {
  key: string;
  name: string;
  state: "kept" | "lost";
  seen?: boolean | null;
  penalty?: boolean;
}

export const OBJECTIVES_SETTLING_READ_EVERY_MS = 5_000;

const LABELS: Record<Side, { lost: StringKey; kept: StringKey; tally: StringKey }> = {
  attack: { lost: "objective.lost", kept: "objective.kept", tally: "objective.tally" },
  defence: { lost: "objective.lost.defence", kept: "objective.kept.defence", tally: "objective.tally.defence" },
};

export function objectiveLossLabel(objective: Pick<ObjectiveShown, "state" | "penalty">, side: Side): string {
  if (objective.state === "lost" && objective.penalty) return t("objective.lost_by_penalty");
  return t(objective.state === "lost" ? LABELS[side].lost : LABELS[side].kept);
}

function tallyOf(objectives: ObjectiveShown[], side: Side): string | undefined {
  if (!objectives.length) return undefined;
  const taken = objectives.filter((objective) => objective.state === "lost" && !objective.penalty).length;
  const penalties = objectives.filter((objective) => objective.state === "lost" && objective.penalty).length;
  const tally = t(LABELS[side].tally, { lost: taken, total: objectives.length });
  return penalties ? `${tally} · ${t("objective.tally.penalty", { count: penalties })}` : tally;
}

function LossBadge({ objective, side, keptTone }: { objective: ObjectiveShown; side: Side; keptTone?: "muted" }) {
  return objective.state === "lost"
    ? <Badge tone="danger">{objectiveLossLabel(objective, side)}</Badge>
    : <Badge tone={keptTone}>{objectiveLossLabel(objective, side)}</Badge>;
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
  const ended = state.data?.phase === "ended";
  return { objectives, ended, error: state.error, loading: state.loading && !state.data };
}

const JUDGING_EVENTS = ["round.ended", "round.judged"];
const JUDGED_READ_EVERY_MS = 10_000;

type Marks = Map<string, { detected: boolean; responded: boolean; penalty: boolean }>;

function useJudgedMarks(round: number, ended: boolean): Marks | null {
  const score = useResource("/api/rounds/{round_id}/score/", ended ? { params: { round_id: round } } : null, { refreshOn: { round, kinds: JUDGING_EVENTS } });
  const pending = !ended || !score.data || score.data.pending;
  const { reload } = score;
  useEffect(() => {
    if (!ended || !score.data?.pending) return undefined;
    const timer = setInterval(reload, JUDGED_READ_EVERY_MS);
    return () => clearInterval(timer);
  }, [ended, score.data?.pending, reload]);
  if (pending || !score.data) return null;
  return new Map(score.data.objectives.lost.map((lost) => [lost.key, { detected: lost.detected, responded: lost.responded, penalty: lost.penalty }]));
}

function SeenBadge({ seen }: { seen: boolean | null }) {
  if (seen === null) return <Badge tone="muted">{t("mark.pending")}</Badge>;
  return seen ? <Badge tone="info">{t("objective.seen")}</Badge> : <Badge tone="muted">{t("objective.unseen")}</Badge>;
}

function MarkBadge({ label, on }: { label: StringKey; on: boolean }) {
  return <Badge tone={on ? "info" : "muted"}>{t(label, { mark: t(on ? "mark.yes" : "mark.no") })}</Badge>;
}

function ObjectiveBadges({ objective, side, marks }: { objective: ObjectiveShown; side: Side; marks: Marks | null }) {
  const judged = objective.state === "lost" && !objective.penalty ? marks?.get(objective.key) : undefined;
  return (
    <Badges>
      <LossBadge objective={objective} side={side} />
      {judged ? (
        <>
          <MarkBadge label="r24.objective.detected" on={judged.detected} />
          <MarkBadge label="r24.objective.responded" on={judged.responded} />
        </>
      ) : objective.state === "lost" && !objective.penalty && objective.seen !== undefined && <SeenBadge seen={objective.seen} />}
    </Badges>
  );
}

function ObjectiveCard({ objective, side, marks }: { objective: ObjectiveShown; side: Side; marks: Marks | null }) {
  return (
    <AsideCard title={objective.name} lost={objective.state === "lost"}>
      <ObjectiveBadges objective={objective} side={side} marks={marks} />
    </AsideCard>
  );
}

export function Objectives({ round, side, placement }: PaneProps) {
  const { objectives, ended, error, loading } = useObjectives(round, side);
  const marks = useJudgedMarks(round, ended && placement !== "aside");
  const tally = tallyOf(objectives, side);
  const body = loading ? <Loading>{t("common.loading")}</Loading> : error ? <ErrorNotice error={error} /> : null;
  useDockTitle(t("pane.objectives"), tally, !loading && !error && objectives.length === 0);

  if (placement === "aside") {
    return (
      <AsideCard>
        {body ?? objectives.map((objective) => (
          <RowLine key={objective.key}>
            <span>{objective.name}</span>
            <LossBadge objective={objective} side={side} keptTone="muted" />
          </RowLine>
        ))}
      </AsideCard>
    );
  }
  if (placement === "aside-lead") {
    return (
      <>
        {body ?? objectives.map((objective) => <ObjectiveCard key={objective.key} objective={objective} side={side} marks={marks} />)}
        {side === "defence" && <DefenceSpentOrigins round={round} />}
      </>
    );
  }
  return (
    <Pane title={t("pane.objectives")} meta={tally}>
      {body ?? (error ? errorText(error) : <Stack gap="sm">{objectives.map((objective) => <ObjectiveCard key={objective.key} objective={objective} side={side} marks={marks} />)}</Stack>)}
    </Pane>
  );
}
