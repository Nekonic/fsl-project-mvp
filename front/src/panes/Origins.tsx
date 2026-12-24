import type { ComponentChildren } from "preact";
import { useAction, useResource } from "../api/hooks";
import type { Schemas } from "../api/client";
import { clock, count } from "../format";
import { t } from "../strings";
import { useSecondsWhile } from "../elapsed";
import { AsideCard, PaneColumn, ErrorNotice, KeyValue, Loading, Pane, Parts, Select, Stack, Text, type Option } from "../ui";
import type { PaneProps } from "./types";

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

function originName(remaining: Remaining): ComponentChildren {
  return remaining.origin ? <Parts items={[remaining.origin.ip, regionName(remaining.origin.label)].filter(Boolean)} /> : t("common.none");
}

const SPENT_BY_DEFENCE = new Set(["deny", "limit_req"]);

function spentParts(origin: OriginLine): string[] {
  return [origin.ip, clock(origin.spent_at), SPENT_BY_DEFENCE.has(origin.spent_by) ? origin.spent_by : ""].filter(Boolean);
}

function SpentLine({ origin }: { origin: OriginLine }) {
  const parts = spentParts(origin);
  return (
    <Text mono>
      <span class="spent-line parts">{parts.map((part, index) => <span key={index} class="spent-part part">{part}</span>)}</span>
    </Text>
  );
}

function newestSpentFirst(origins: OriginLine[]): OriginLine[] {
  return origins.filter((origin) => origin.spent_at).sort((a, b) => Date.parse(b.spent_at ?? "") - Date.parse(a.spent_at ?? ""));
}

function SpentList({ state }: { state: AttackState }) {
  return (
    <div class="spent-list">
      {newestSpentFirst(state.origins).map((origin) => <SpentLine key={origin.ip} origin={origin} />)}
    </div>
  );
}

type AttackStateRead = ReturnType<typeof useAttackState>;

function useChooseOrigin(round: number, state: AttackStateRead) {
  const choose = useAction("post", "/api/rounds/{round_id}/attack/origins/choose/");
  const seconds = useSecondsWhile(choose.busy);
  const { data, setData, reload } = state;
  const wear = async (ip: string) => {
    const said = await choose.run({ params: { round_id: round }, body: { ip } });
    if (!said) return;
    if (data) setData({ ...data, remaining: said.remaining });
    reload();
  };
  return { choose, seconds, wear };
}

type ChooseOriginRun = ReturnType<typeof useChooseOrigin>;

function CurrentOrigin({ remaining, switching }: { remaining: Remaining | undefined; switching: ChooseOriginRun }) {
  if (switching.choose.busy) return <Text>{t("origins.switching", { seconds: switching.seconds })}</Text>;
  if (remaining?.origin && remaining.origin_spent) {
    return (
      <Stack gap="sm">
        <Text mono>{originName(remaining)}</Text>
        <Text tone="danger" strong>{t("origins.current_spent")}</Text>
      </Stack>
    );
  }
  return <Text mono>{remaining?.origin ? originName(remaining) : "\u00a0"}</Text>;
}

export function choosableOrigins(state: AttackState): OriginLine[] {
  const worn = state.remaining.origin?.ip;
  return state.origins.filter((origin) => !origin.spent_at || origin.ip === worn);
}

function originOption(origin: OriginLine): Option {
  return { value: origin.ip, label: [origin.ip, regionName(origin.label)].filter(Boolean).join(" ") };
}

function ChooseOrigin({ state, switching }: { state: AttackState; switching: ChooseOriginRun }) {
  const { choose, wear } = switching;
  const worn = state.remaining.origin?.ip ?? "";
  const options = choosableOrigins(state).map(originOption);
  return (
    <Stack gap="sm">
      <Select mono value={worn} options={worn ? options : [{ value: "", label: "\u00a0" }, ...options]} disabled={!attackWritesOpen(state) || choose.busy}
        label={t("origins.current")} onValue={(ip) => { if (ip && ip !== worn) void wear(ip); }} />
      {choose.error && <ErrorNotice error={choose.error} />}
    </Stack>
  );
}

export function SpentCard({ state }: { state: AttackState }) {
  if (!state.origins.some((origin) => origin.spent_at)) return null;
  return (
    <AsideCard>
      <Stack gap="sm">
        <Text strong>{t("origins.spent")}</Text>
        <SpentList state={state} />
      </Stack>
    </AsideCard>
  );
}

function poolNotFilled(state: AttackState): boolean {
  return state.phase !== "running" && state.phase !== "ended" && state.remaining.total === 0;
}

function leftValue(state: AttackState): string | undefined {
  if (poolNotFilled(state)) return undefined;
  return `${count(state.remaining.left)} / ${count(state.remaining.total)}`;
}

export function Origins({ round }: PaneProps) {
  const state = useAttackState(round);
  const switching = useChooseOrigin(round, state);
  const shown = state.data;

  if (!shown) {
    return <Pane title={t("pane.origins")}>{state.error ? <ErrorNotice error={state.error} /> : <Loading>{t("common.loading")}</Loading>}</Pane>;
  }

  const remaining = shown.remaining;
  const currentLine: [ComponentChildren, ComponentChildren] | null = remaining.origin || switching.choose.busy ? [t("origins.current"), <CurrentOrigin remaining={remaining} switching={switching} />] : null;
  return (
    <Pane title={t("pane.origins")}>
      <PaneColumn>
        <KeyValue items={[...(currentLine ? [currentLine] : []), [t("origins.left"), <Text mono>{leftValue(shown) ?? "\u00a0"}</Text>]]} />
        <ChooseOrigin state={shown} switching={switching} />
        <SpentCard state={shown} />
      </PaneColumn>
    </Pane>
  );
}

export function useOriginSpent(round: number, side: "attack" | "defence"): { all: boolean; ip: string; answered: boolean } {
  const state = useResource("/api/rounds/{round_id}/attack/state/", side === "attack" ? { params: { round_id: round } } : null, { refreshOn: { round, kinds: ORIGIN_EVENTS } });
  const remaining = state.data?.phase === "running" ? state.data.remaining : undefined;
  return {
    all: remaining?.left === 0,
    ip: remaining?.origin_spent ? remaining.origin?.ip ?? "" : "",
    answered: side !== "attack" || state.data !== undefined || state.error !== undefined,
  };
}
