import { useResource, useSession } from "../api/hooks";
import { Console } from "../console/Console";
import { RoundHeader } from "../console/RoundHeader";
import { SANDBOX_OPENS, layouts, type RailEntry } from "../layouts";
import { LimitWarningBanner } from "../panes/LimitWarning";
import { useAttackState } from "../panes/Origins";
import type { Side } from "../panes/types";
import type { PageProps } from "../routes";
import { rememberLootTaken, rememberMatchup, rememberedLootTaken, rememberedMatchup, roundGlimpse } from "../roundMemory";
import { t } from "../strings";
import { Loading } from "../ui";

export function useSandbox(round: number): boolean | undefined {
  const read = useResource("/api/rounds/{round_id}/", { params: { round_id: round } });
  rememberMatchup(round, read.data?.matchup);
  const matchup = read.data?.matchup ?? rememberedMatchup(round);
  if (matchup === undefined && !read.error) return undefined;
  return matchup === "sandbox";
}

export function MatchupLoading() {
  return <Loading>{t("common.loading")}</Loading>;
}

export function attackRail(rail: RailEntry[], staff: boolean, lootTaken: boolean): RailEntry[] {
  return rail
    .filter((entry) => !entry.staff || staff)
    .map((entry) => (entry.pane === "loot" && !lootTaken ? { ...entry, reserved: true } : entry));
}

function useAttackRail(round: number, rail: RailEntry[]): RailEntry[] {
  const state = useAttackState(round);
  const wargame = roundGlimpse(round)?.wargame;
  rememberLootTaken(wargame, state.data?.takes_loot);
  const lootTaken = (state.data?.takes_loot ?? rememberedLootTaken(wargame)) === true;
  const staff = Boolean(useSession().me?.is_staff);
  return attackRail(rail, staff, lootTaken);
}

export function SandboxConsole({ round, side }: { round: number; side: Side }) {
  const rail = useAttackRail(round, layouts.sandbox.rail);
  return (
    <Console spec={layouts.sandbox} round={round} side={side} title={t("page.console")} rail={rail} open={SANDBOX_OPENS[side]}
      header={<><RoundHeader round={round} side={side} sandbox /><LimitWarningBanner round={round} /></>} />
  );
}

function AttackConsole({ round }: { round: number }) {
  const rail = useAttackRail(round, layouts.attack.rail);
  return <Console spec={layouts.attack} round={round} title={t("page.attack")} rail={rail} header={<RoundHeader round={round} side="attack" />} />;
}

export function RoundAttack({ params }: PageProps) {
  const round = Number(params.round);
  const sandbox = useSandbox(round);
  if (sandbox === undefined) return <MatchupLoading />;
  return sandbox ? <SandboxConsole round={round} side="attack" /> : <AttackConsole round={round} />;
}
