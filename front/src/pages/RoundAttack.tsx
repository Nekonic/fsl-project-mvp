import { useSession } from "../api/hooks";
import { Console } from "../console/Console";
import { RoundHeader } from "../console/RoundHeader";
import { layouts } from "../layouts";
import { OriginsSpentBanner, useAttackState } from "../panes/Origins";
import type { PageProps } from "../routes";
import { t } from "../strings";

export function RoundAttack({ params }: PageProps) {
  const round = Number(params.round);
  const state = useAttackState(round);
  const lootTaken = state.data?.takes_loot === true;
  const staff = Boolean(useSession().me?.is_staff);
  const spec = layouts.attack;
  const aside = spec.aside.filter((pane) => (pane !== "loot" || lootTaken) && (pane !== "cases" || staff));
  return (
    <Console
      spec={spec}
      round={round}
      title={t("page.attack")}
      rail={lootTaken ? spec.rail : spec.rail.filter((entry) => entry.pane !== "loot")}
      aside={aside}
      header={<><RoundHeader round={round} side="attack" target={state.data?.target?.public_url ?? undefined} /><OriginsSpentBanner round={round} /></>}
    />
  );
}
