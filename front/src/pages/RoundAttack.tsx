import { useSession } from "../api/hooks";
import { Console } from "../console/Console";
import { RoundHeader } from "../console/RoundHeader";
import { layouts } from "../layouts";
import { useAttackState } from "../panes/Origins";
import type { PageProps } from "../routes";
import { rememberLootTaken, rememberedLootTaken, roundGlimpse } from "../roundMemory";
import { t } from "../strings";

export function RoundAttack({ params }: PageProps) {
  const round = Number(params.round);
  const state = useAttackState(round);
  const wargame = roundGlimpse(round)?.wargame;
  rememberLootTaken(wargame, state.data?.takes_loot);
  const lootTaken = (state.data?.takes_loot ?? rememberedLootTaken(wargame)) === true;
  const staff = Boolean(useSession().me?.is_staff);
  const spec = layouts.attack;
  const rail = spec.rail
    .filter((entry) => !entry.staff || staff)
    .map((entry) => (entry.pane === "loot" && !lootTaken ? { ...entry, reserved: true } : entry));
  return <Console spec={spec} round={round} title={t("page.attack")} rail={rail} header={<RoundHeader round={round} side="attack" />} />;
}
