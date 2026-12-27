import { useEffect, useRef, useState } from "preact/hooks";
import { useResource } from "../api/hooks";
import type { Schemas } from "../api/client";
import { t } from "../strings";
import { Icon } from "../ui";

export type ObjectiveLine = Schemas["ObjectiveLine"];

export const OBJECTIVE_EVENTS = ["objective.lost", "round.started", "round.ended"];
export const FRESH_FOR_MS = 4_000;

export function useObjectives(round: number, shown: boolean): ObjectiveLine[] {
  const state = useResource("/api/rounds/{round_id}/attack/state/", shown ? { params: { round_id: round } } : null, { refreshOn: { round, kinds: OBJECTIVE_EVENTS } });
  return shown ? state.data?.objectives ?? [] : [];
}

function taken(line: ObjectiveLine): boolean {
  return line.state === "lost" && !line.penalty;
}

export function objectiveCount(lines: ObjectiveLine[]): { done: number; total: number } {
  return { done: lines.filter(taken).length, total: lines.length };
}

function useFresh(lines: ObjectiveLine[]): ReadonlySet<string> {
  const seen = useRef<Set<string> | undefined>(undefined);
  const [fresh, setFresh] = useState<ReadonlySet<string>>(new Set());
  const doneKeys = lines.filter(taken).map((line) => line.key).join(",");
  const listed = lines.length > 0;
  useEffect(() => {
    if (!listed) return undefined;
    const before = seen.current;
    const now = new Set(doneKeys ? doneKeys.split(",") : []);
    seen.current = now;
    if (!before) return undefined;
    const added = [...now].filter((key) => !before.has(key));
    if (!added.length) return undefined;
    setFresh(new Set(added));
    const timer = setTimeout(() => setFresh(new Set()), FRESH_FOR_MS);
    return () => clearTimeout(timer);
  }, [doneKeys, listed]);
  return fresh;
}

function ObjectiveRow({ line, fresh }: { line: ObjectiveLine; fresh: boolean }) {
  const done = taken(line);
  return (
    <li class={["objective", done ? "is-done" : "", fresh ? "is-fresh" : ""].filter(Boolean).join(" ")}>
      <span class="objective-mark" aria-hidden="true">{done && <Icon name="check" size={12} />}</span>
      <span class="objective-name">{line.name}</span>
      {done && <span class="objective-lost">{t("objective.lost")}</span>}
    </li>
  );
}

export function Objectives({ lines }: { lines: ObjectiveLine[] }) {
  const fresh = useFresh(lines);
  if (!lines.length) return null;
  return (
    <section class="objectives" aria-label={t("memo.objectives")}>
      <h4 class="objectives-head">{t("memo.objectives")}</h4>
      <ol class="objectives-list">
        {lines.map((line) => <ObjectiveRow key={line.key} line={line} fresh={fresh.has(line.key)} />)}
      </ol>
    </section>
  );
}
