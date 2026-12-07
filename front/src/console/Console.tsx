import type { ComponentChildren } from "preact";
import { useState } from "preact/hooks";
import { sideOf, type ConsoleSpec, type RailEntry } from "../layouts";
import { setHash, usePlace } from "../router";
import { t } from "../strings";
import { ConsoleLayout, KeptPane, Rail, type Crumb, type RailItem } from "../ui";
import { Memo } from "./Memo";
import { roundGone } from "./RoundHeader";
import { AppPage } from "../shell/AppPage";
import { useResource } from "../api/hooks";
import { rangeCrumbs } from "../pages/Result";
import { rememberRound, roundGlimpse } from "../roundMemory";
import { isPaneId, panes, type PaneId } from "../panes/registry";
import type { Side } from "../panes/types";

export interface ConsoleProps {
  spec: ConsoleSpec;
  round: number;
  side?: Side;
  title: string;
  crumbs?: Crumb[];
  header?: ComponentChildren;
  rail?: RailEntry[];
  open?: PaneId;
}

const TEAM = { attack: "side.attack.team", defence: "side.defence.team" } as const;

export function railItems(rail: RailEntry[]): RailItem[] {
  return rail.map((entry) => ({
    id: entry.pane, label: t(entry.label), icon: entry.icon, reserved: entry.reserved,
    group: entry.side ? { label: t(TEAM[entry.side]), side: entry.side } : undefined,
  }));
}

function PaneSlot({ id, round, side }: { id: PaneId; round: number; side: Side }) {
  const Shown = panes[id];
  return <Shown round={round} side={side} />;
}

export function Console({ spec, round, side = spec.side, title, crumbs, header, rail = spec.rail, open }: ConsoleProps) {
  const place = usePlace();
  const read = useResource("/api/rounds/{round_id}/", { params: { round_id: round } });
  rememberRound(read.data);
  const rangeCrumb = rangeCrumbs(read.data ?? roundGlimpse(round));
  const onRail = (id: string) => rail.some((entry) => entry.pane === id && !entry.reserved);
  const fromHash = isPaneId(place.hash) && onRail(place.hash) ? place.hash : undefined;
  const first = rail[0]?.pane;
  const active = fromHash ?? (open && onRail(open) ? open : first);
  const [visited, setVisited] = useState<PaneId[]>([]);
  const mounted = active && !visited.includes(active) ? [...visited, active] : visited;
  const sideFor = (id: PaneId) => sideOf(rail.find((entry) => entry.pane === id), side);
  const memoSide = active ? sideFor(active) : side;
  if (mounted !== visited) setVisited(mounted);

  if (roundGone(read.error)) {
    return (
      <AppPage console title={title} crumbs={crumbs ?? [...rangeCrumb, { label: title }]}>
        {header}
      </AppPage>
    );
  }

  return (
    <AppPage console title={title} crumbs={crumbs ?? [...rangeCrumb, { label: title }]}>
      {header}
      <ConsoleLayout
        rail={rail.length > 0 && active
          ? <Rail items={railItems(rail)} value={active} onSelect={setHash} />
          : undefined}
      >
        {mounted.filter((id) => onRail(id)).map((id) => (
          <KeptPane key={id} shown={id === active}>
            <PaneSlot id={id} round={round} side={sideFor(id)} />
          </KeptPane>
        ))}
        <Memo key={memoSide} round={round} side={memoSide} />
      </ConsoleLayout>
    </AppPage>
  );
}
