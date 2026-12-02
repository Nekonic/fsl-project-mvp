import { useAction, useResource } from "../api/hooks";
import { useDockTitle } from "../console/dockTitle";
import type { Schemas } from "../api/client";
import { clock, count } from "../format";
import { t, tFor } from "../strings";
import { AsideCard, AsideHead, Banner, ConfirmButton, ErrorNotice, Fold, KeyValue, Loading, Pane, Stack, Text } from "../ui";
import type { PaneProps } from "./types";

export const ORIGIN_EVENTS = ["origin.spent", "origin.switched", "origins.spent", "action.sent", "round.started", "round.ended"];

export type AttackState = Schemas["AttackState"];
type Remaining = Schemas["Remaining"];
type OriginLine = Schemas["OriginLine"];

export function useAttackState(round: number) {
  return useResource("/api/rounds/{round_id}/attack/state/", { params: { round_id: round } }, { refreshOn: { round, kinds: ORIGIN_EVENTS } });
}

export function attackWritesOpen(state: AttackState | undefined): boolean {
  return state?.phase === "running" && state.remaining.left > 0;
}

const REGION_NAMES = new Intl.DisplayNames(["ko"], { type: "region" });

function regionName(label: string): string {
  if (!/^[A-Z]{2}$/.test(label)) return label;
  try {
    return REGION_NAMES.of(label) ?? label;
  } catch {
    return label;
  }
}

function originName(remaining: Remaining): string {
  return remaining.origin ? [remaining.origin.ip, regionName(remaining.origin.label)].filter(Boolean).join(" · ") : t("common.none");
}

function spentParts(origin: OriginLine): string[] {
  const by = origin.spent_by ? tFor("origins.spent_by", origin.spent_by) : "";
  return [origin.ip, clock(origin.spent_at), by].filter(Boolean);
}

function SpentLine({ origin }: { origin: OriginLine }) {
  const parts = spentParts(origin);
  return (
    <Text mono>
      {parts.map((part, index) => <span key={index} class="spent-part">{index ? ` · ${part}` : part}</span>)}
    </Text>
  );
}

function SpentList({ state }: { state: AttackState }) {
  const spent = state.origins.filter((origin) => origin.spent_at);
  if (!spent.length) return <Text tone="muted">{t("common.none")}</Text>;
  return (
    <Stack gap="sm">
      {spent.map((origin) => <SpentLine key={origin.ip} origin={origin} />)}
    </Stack>
  );
}

function OriginsCard({ state, round, onChanged }: { state: AttackState; round: number; onChanged: () => void }) {
  const next = useAction("post", "/api/rounds/{round_id}/attack/origins/next/");
  const giveUpOrigin = async () => {
    if (await next.run({ params: { round_id: round } })) onChanged();
  };
  return (
    <AsideCard>
      <KeyValue items={[[t("origins.spent"), <SpentList state={state} />]]} />
      <Text small tone="muted">{t("origins.rule")}</Text>
      <Fold lines={[t("origins.rule.deny_listed"), t("origins.rule.crs_only")]} />
      {attackWritesOpen(state) && (
        <span>
          <ConfirmButton small busy={next.busy} confirm={t("origins.next_confirm")} onConfirm={() => void giveUpOrigin()}>{t("origins.next")}</ConfirmButton>
        </span>
      )}
      {next.error && <ErrorNotice error={next.error} />}
    </AsideCard>
  );
}

function poolNotFilled(state: AttackState): boolean {
  return state.phase !== "running" && state.phase !== "ended" && state.remaining.total === 0;
}

function leftValue(state: AttackState): string {
  if (poolNotFilled(state)) return t("origins.before_start");
  return `${count(state.remaining.left)} / ${count(state.remaining.total)}`;
}

export function Origins({ round, placement }: PaneProps) {
  const state = useAttackState(round);
  const shown = state.data;
  useDockTitle(t(placement === "aside-lead" ? "origins.left" : "pane.origins"));

  if (!shown) {
    const waiting = state.error ? <ErrorNotice error={state.error} /> : <Loading>{t("common.loading")}</Loading>;
    return placement === "main" ? <Pane title={t("pane.origins")}>{waiting}</Pane> : <AsideCard title={t("pane.origins")}>{waiting}</AsideCard>;
  }

  const remaining = shown.remaining;
  const current = <KeyValue items={[[t("origins.current"), <Text mono>{originName(remaining)}</Text>], [t("origins.left"), <Text mono>{leftValue(shown)}</Text>]]} />;
  const origins = <OriginsCard state={shown} round={round} onChanged={state.reload} />;

  if (placement === "aside-lead") {
    return (
      <>
        <AsideHead title={t("origins.left")} value={<Text mono>{leftValue(shown)}</Text>} sub={[t("origins.current"), <Text mono>{originName(remaining)}</Text>]} />
        {origins}
      </>
    );
  }
  if (placement === "aside") {
    return (
      <>
        <AsideCard title={t("pane.origins")} meta={<Text mono>{leftValue(shown)}</Text>}>{current}</AsideCard>
        {origins}
      </>
    );
  }
  return (
    <Pane title={t("pane.origins")} meta={<Text mono>{leftValue(shown)}</Text>}>
      {current}
      {origins}
    </Pane>
  );
}

export function OriginsSpentBanner({ round }: { round: number }) {
  const state = useAttackState(round);
  if (state.data?.phase !== "running" || state.data.remaining.left > 0) return null;
  return <Banner tone="danger" title={t("error.origins_spent")} />;
}
