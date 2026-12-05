import type { ComponentChildren } from "preact";
import { useState } from "preact/hooks";
import type { ConsoleSpec, RailEntry } from "../layouts";
import { setHash, usePlace } from "../router";
import { t } from "../strings";
import { ConsoleLayout, KeptPane, Rail, type Crumb } from "../ui";
import { AsideDock } from "./AsideDock";
import { roundGone } from "./RoundHeader";
import { AppPage } from "../shell/AppPage";
import { useResource } from "../api/hooks";
import { rangeCrumbs } from "../pages/Result";
import { rememberRound, roundGlimpse } from "../roundMemory";
import { isPaneId, panes, type PaneId } from "../panes/registry";
import type { Placement, Side } from "../panes/types";

export interface ConsoleProps {
  spec: ConsoleSpec;
  round: number;
  side?: Side;
  title: string;
  crumbs?: Crumb[];
  header?: ComponentChildren;
  rail?: RailEntry[];
  asideLead?: PaneId;
  aside?: PaneId[];
  open?: PaneId;
}

function PaneSlot({ id, round, side, placement }: { id: PaneId; round: number; side: Side; placement: Placement }) {
  const Shown = panes[id];
  return <Shown round={round} side={side} placement={placement} />;
}

export function Console({ spec, round, side = spec.side, title, crumbs, header, rail = spec.rail, asideLead = spec.asideLead, aside = spec.aside, open }: ConsoleProps) {
  const place = usePlace();
  const read = useResource("/api/rounds/{round_id}/", { params: { round_id: round } });
  rememberRound(read.data);
  const rangeCrumb = rangeCrumbs(read.data ?? roundGlimpse(round));
  const onRail = (id: string) => rail.some((entry) => entry.pane === id && !entry.reserved);
  const asideShown = asideLead ? [asideLead, ...aside] : aside;
  const fromHash = isPaneId(place.hash) && onRail(place.hash) ? place.hash : undefined;
  const first = rail[0]?.pane;
  const active = fromHash ?? (open && onRail(open) ? open : first);
  const [visited, setVisited] = useState<PaneId[]>([]);
  const mounted = active && !visited.includes(active) ? [...visited, active] : visited;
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
          ? <Rail items={rail.map((entry) => ({ id: entry.pane, label: t(entry.label), icon: entry.icon, reserved: entry.reserved }))} value={active} onSelect={setHash} />
          : undefined}
        aside={asideShown.length > 0
          ? <AsideDock side={side} ids={asideShown} heights={spec.asideHeights} render={(id) => isPaneId(id) && <PaneSlot id={id} round={round} side={side} placement={id === asideLead ? "aside-lead" : "aside"} />} />
          : undefined}
      >
        {mounted.filter((id) => onRail(id)).map((id) => (
          <KeptPane key={id} shown={id === active}>
            <PaneSlot id={id} round={round} side={side} placement="main" />
          </KeptPane>
        ))}
      </ConsoleLayout>
    </AppPage>
  );
}
