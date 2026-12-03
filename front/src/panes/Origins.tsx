import type { ComponentChildren } from "preact";
import { useAction, useResource } from "../api/hooks";
import { useDockTitle } from "../console/dockTitle";
import type { Schemas } from "../api/client";
import { clock, count } from "../format";
import { t } from "../strings";
import { AsideCard, Banner, ConfirmButton, ErrorNotice, KeyValue, Loading, Pane, Stack, Text } from "../ui";
import type { PaneProps } from "./types";

type KeyValueItem = [ComponentChildren, ComponentChildren];

export const ORIGIN_EVENTS = ["origin.spent", "origin.refused", "origin.switched", "origins.spent", "action.sent", "round.started", "round.ended"];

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

const SPENT_BY_DEFENCE = new Set(["deny", "limit_req"]);

function spentParts(origin: OriginLine): string[] {
  return [origin.ip, clock(origin.spent_at), SPENT_BY_DEFENCE.has(origin.spent_by) ? origin.spent_by : ""].filter(Boolean);
}

function SpentLine({ origin }: { origin: OriginLine }) {
  const parts = spentParts(origin);
  return (
    <Text mono>
      <span class="spent-line">{parts.map((part, index) => <span key={index} class="spent-part">{index ? ` · ${part}` : part}</span>)}</span>
    </Text>
  );
}

function SpentList({ state }: { state: AttackState }) {
  const spent = state.origins.filter((origin) => origin.spent_at);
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
  const anySpent = state.origins.some((origin) => origin.spent_at);
  if (!anySpent && !attackWritesOpen(state) && !next.error) return null;
  return (
    <AsideCard>
      {anySpent && (
        <Stack gap="sm">
          <Text tone="muted">{t("origins.spent")}</Text>
          <SpentList state={state} />
        </Stack>
      )}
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
  useDockTitle(t(placement === "aside-lead" ? "origins.left" : "pane.origins"), shown ? leftValue(shown) : undefined);

  if (!shown) {
    const waiting = state.error ? <ErrorNotice error={state.error} /> : <Loading>{t("common.loading")}</Loading>;
    return placement === "main" ? <Pane title={t("pane.origins")}>{waiting}</Pane> : <AsideCard>{waiting}</AsideCard>;
  }

  const remaining = shown.remaining;
  const current = <KeyValue items={[[t("origins.current"), <Text mono>{originName(remaining)}</Text>], [t("origins.left"), <Text mono>{leftValue(shown)}</Text>]]} />;
  const origins = <OriginsCard state={shown} round={round} onChanged={state.reload} />;

  if (placement === "aside-lead") {
    return (
      <>
        <KeyValue items={[
          ...(shown.target?.public_url ? [[t("home.target"), <Text mono>{shown.target.public_url}</Text>] satisfies KeyValueItem] : []),
          [t("origins.current"), <Text mono>{originName(remaining)}</Text>],
        ]} />
        {origins}
      </>
    );
  }
  if (placement === "aside") {
    return (
      <>
        <AsideCard>{current}</AsideCard>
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
