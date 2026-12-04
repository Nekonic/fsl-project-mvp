import { useEffect } from "preact/hooks";
import { useResource } from "../api/hooks";
import { count } from "../format";
import { t, type StringKey } from "../strings";
import { useDockTitle } from "../console/dockTitle";
import { useRoundOver } from "../console/roundOver";
import { rememberedObjectives, rememberObjectives, roundGlimpse } from "../roundMemory";
import { AsideCard, Badge, ErrorNotice, Loading, Pane } from "../ui";
import { cx } from "../ui/classes";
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
  const wargame = roundGlimpse(round)?.wargame;
  const read: ObjectiveShown[] = state.data?.objectives ?? [];
  rememberObjectives(wargame, read);
  const objectives: ObjectiveShown[] = read.length ? read : rememberedObjectives(wargame).map(({ key, name }) => ({ key, name, state: "kept" as const }));
  const settling = read.some((objective) => objective.state === "lost" && !objective.penalty && objective.seen === null);
  useEffect(() => {
    if (!settling) return undefined;
    const timer = setInterval(reload, OBJECTIVES_SETTLING_READ_EVERY_MS);
    return () => clearInterval(timer);
  }, [settling, reload]);
  const { over } = useRoundOver(round);
  const ended = state.data?.phase === "ended" || over;
  return { objectives, ended, error: state.error, loading: state.loading && !state.data && !objectives.length };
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

function MarkBadge({ label, on }: { label: StringKey; on: boolean }) {
  return <Badge tone={on ? "info" : "neutral"}>{t(label, { mark: t(on ? "mark.yes" : "mark.no") })}</Badge>;
}

export function respondedText(responded: boolean, seconds: number | null): string {
  const mark = t(responded ? "mark.yes" : "mark.no");
  if (!responded || seconds === null) return t("r24.objective.responded", { mark });
  return t("r31.objective.responded_in", { mark, seconds: count(Math.round(seconds)) });
}

const BLANK = "\u00a0";

function ReservedBadge() {
  return <Badge reserved>{BLANK}</Badge>;
}

function ObjectiveMarks({ objective, marks, ended }: { objective: ObjectiveShown; marks: Marks | null; ended: boolean }) {
  const judged = objective.state === "lost" && !objective.penalty ? marks?.get(objective.key) : undefined;
  const seen = !ended && objective.state === "lost" && !objective.penalty && typeof objective.seen === "boolean" ? objective.seen : null;
  return (
    <span class="badges objective-marks">
      {judged ? <MarkBadge label="r24.objective.detected" on={judged.detected} />
        : seen !== null ? <MarkBadge label="r24.objective.detected" on={seen} />
          : <ReservedBadge />}
      {judged ? <Badge tone={judged.responded ? "info" : "neutral"}>{respondedText(judged.responded, judged.responseSeconds)}</Badge>
        : <ReservedBadge />}
    </span>
  );
}

function ObjectiveLine({ objective, side, marks, ended }: { objective: ObjectiveShown; side: Side; marks: Marks | null; ended: boolean }) {
  return (
    <div class={cx("objective-line", objective.state === "lost" && "is-lost")}>
      <div class="objective-head">
        <span>{objective.name}</span>
        <LossBadge objective={objective} side={side} />
      </div>
      <ObjectiveMarks objective={objective} marks={marks} ended={ended} />
    </div>
  );
}

export function Objectives({ round, side, placement }: PaneProps) {
  const { objectives, ended, error, loading } = useObjectives(round, side);
  const { marks } = useJudgedMarks(round, ended);
  useDockTitle(t("pane.objectives"));
  const body = loading ? <Loading>{t("common.loading")}</Loading> : error && !objectives.length ? <ErrorNotice error={error} /> : (
    <div class="objective-list">
      {objectives.map((objective) => <ObjectiveLine key={objective.key} objective={objective} side={side} marks={marks} ended={ended} />)}
    </div>
  );
  if (placement === "main") return <Pane title={t("pane.objectives")}>{body}</Pane>;
  return <AsideCard>{body}</AsideCard>;
}
