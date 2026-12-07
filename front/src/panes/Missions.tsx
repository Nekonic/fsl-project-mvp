import { useEffect, useRef, useState } from "preact/hooks";
import { useResource } from "../api/hooks";
import type { Schemas } from "../api/client";
import { t } from "../strings";
import { Icon } from "../ui";

export type MissionLine = Schemas["MissionLine"];

export const MISSION_EVENTS = ["mission.done", "objective.lost", "round.started", "round.ended"];
export const FRESH_FOR_MS = 4_000;

export function useMissions(round: number, shown: boolean): MissionLine[] {
  const state = useResource("/api/rounds/{round_id}/attack/state/", shown ? { params: { round_id: round } } : null, { refreshOn: { round, kinds: MISSION_EVENTS } });
  return shown ? state.data?.missions ?? [] : [];
}

export function missionCount(lines: MissionLine[]): { done: number; total: number } {
  return { done: lines.filter((line) => line.done).length, total: lines.length };
}

function useFresh(lines: MissionLine[]): ReadonlySet<string> {
  const seen = useRef<Set<string> | undefined>(undefined);
  const [fresh, setFresh] = useState<ReadonlySet<string>>(new Set());
  const doneKeys = lines.filter((line) => line.done).map((line) => `${line.group}:${line.key}`).join(",");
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

function MissionRow({ line, number, fresh }: { line: MissionLine; number?: number; fresh: boolean }) {
  const lost = line.group === "objective" && line.done;
  return (
    <li class={["mission", line.done ? "is-done" : "", fresh ? "is-fresh" : ""].filter(Boolean).join(" ")}>
      <span class="mission-mark" aria-hidden="true">{line.done ? <Icon name="check" size={12} /> : number}</span>
      <span class="mission-name">{line.name}</span>
      {lost && <span class="mission-lost">{t("objective.lost")}</span>}
    </li>
  );
}

function MissionGroup({ label, lines, numbered, fresh }: { label: string; lines: MissionLine[]; numbered: boolean; fresh: ReadonlySet<string> }) {
  if (!lines.length) return null;
  return (
    <section class="missions-group" aria-label={label}>
      <h4 class="missions-head">{label}</h4>
      <ol class="missions-list">
        {lines.map((line, index) => (
          <MissionRow key={line.key} line={line} number={numbered ? index + 1 : undefined} fresh={fresh.has(`${line.group}:${line.key}`)} />
        ))}
      </ol>
    </section>
  );
}

export function Missions({ lines }: { lines: MissionLine[] }) {
  const fresh = useFresh(lines);
  const steps = lines.filter((line) => line.group === "step");
  const objectives = lines.filter((line) => line.group === "objective");
  if (!lines.length) return null;
  return (
    <div class="missions">
      <MissionGroup label={t("missions.steps")} lines={steps} numbered fresh={fresh} />
      <MissionGroup label={t("missions.objectives")} lines={objectives} numbered={false} fresh={fresh} />
    </div>
  );
}
