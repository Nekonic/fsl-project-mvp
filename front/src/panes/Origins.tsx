import { useLayoutEffect, useRef } from "preact/hooks";
import type { ComponentChildren } from "preact";
import { useAction, useResource } from "../api/hooks";
import { useDockTitle } from "../console/dockTitle";
import type { Schemas } from "../api/client";
import { clock, count } from "../format";
import { t } from "../strings";
import { useSecondsWhile } from "../elapsed";
import { AsideCard, ConfirmButton, ErrorNotice, KeyValue, Loading, Pane, Parts, Stack, Text } from "../ui";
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

export function newestSpentFirst(origins: OriginLine[]): OriginLine[] {
  return origins.filter((origin) => origin.spent_at).sort((a, b) => Date.parse(b.spent_at ?? "") - Date.parse(a.spent_at ?? ""));
}

function SpentList({ state, capped, oneLine = false }: { state: AttackState; capped: boolean; oneLine?: boolean }) {
  const lines = newestSpentFirst(state.origins);
  const list = useRef<HTMLDivElement>(null);
  const newest = lines[0]?.ip ?? "";
  useLayoutEffect(() => {
    if (list.current) list.current.scrollTop = 0;
  }, [newest, lines.length]);
  return (
    <div ref={list} class={["spent-list", capped ? "is-capped" : "", oneLine ? "is-one-line" : ""].filter(Boolean).join(" ")}>
      {lines.map((origin) => <SpentLine key={origin.ip} origin={origin} />)}
    </div>
  );
}

type AttackStateRead = ReturnType<typeof useAttackState>;

function useNextOrigin(round: number, state: AttackStateRead) {
  const next = useAction("post", "/api/rounds/{round_id}/attack/origins/next/");
  const seconds = useSecondsWhile(next.busy);
  const { data, setData, reload } = state;
  const giveUpOrigin = async () => {
    const said = await next.run({ params: { round_id: round } });
    if (!said) return;
    if (data) setData({ ...data, remaining: said.remaining });
    reload();
  };
  return { next, seconds, giveUpOrigin };
}

type NextOriginRun = ReturnType<typeof useNextOrigin>;

function CurrentOrigin({ remaining, switching }: { remaining: Remaining | undefined; switching: NextOriginRun }) {
  if (switching.next.busy) return <Text>{t("origins.switching", { seconds: switching.seconds })}</Text>;
  return <Text mono>{remaining?.origin ? originName(remaining) : "\u00a0"}</Text>;
}

function NextOrigin({ state, switching }: { state: AttackState | undefined; switching: NextOriginRun }) {
  const { next, giveUpOrigin } = switching;
  return (
    <Stack gap="sm">
      <span>
        <ConfirmButton small busy={next.busy} disabled={!attackWritesOpen(state)} confirm={t("origins.next_confirm")} onConfirm={() => void giveUpOrigin()}>{t("origins.next")}</ConfirmButton>
      </span>
      {next.error && <ErrorNotice error={next.error} />}
    </Stack>
  );
}

export function SpentCard({ state, capped = false }: { state: AttackState; capped?: boolean }) {
  if (!state.origins.some((origin) => origin.spent_at)) return null;
  return (
    <AsideCard>
      <Stack gap="sm">
        <Text strong>{t("origins.spent")} {t("common.count", { count: newestSpentFirst(state.origins).length })}</Text>
        <SpentList state={state} capped={capped} />
      </Stack>
    </AsideCard>
  );
}

export function spentLabel(state: AttackState | undefined): string {
  const lost = state ? newestSpentFirst(state.origins).length : 0;
  return lost ? `${t("origins.spent")} ${t("common.count", { count: lost })}` : t("origins.spent");
}

function poolNotFilled(state: AttackState): boolean {
  return state.phase !== "running" && state.phase !== "ended" && state.remaining.total === 0;
}

function leftValue(state: AttackState): string | undefined {
  if (poolNotFilled(state)) return undefined;
  return `${count(state.remaining.left)} / ${count(state.remaining.total)}`;
}

export function Origins({ round, placement }: PaneProps) {
  const state = useAttackState(round);
  const switching = useNextOrigin(round, state);
  const shown = state.data;
  useDockTitle(t(placement === "aside-lead" ? "origins.left" : "pane.origins"), shown ? leftValue(shown) : undefined);

  if (placement === "aside-lead") {
    return (
      <>
        <KeyValue items={[
          [t("origins.current"), <CurrentOrigin remaining={shown?.remaining} switching={switching} />],
          [spentLabel(shown), shown ? <SpentList state={shown} capped oneLine /> : null],
        ]} />
        <NextOrigin state={shown} switching={switching} />
        {state.error && !shown && <ErrorNotice error={state.error} />}
      </>
    );
  }

  if (!shown) {
    const waiting = state.error ? <ErrorNotice error={state.error} /> : <Loading>{t("common.loading")}</Loading>;
    return placement === "main" ? <Pane title={t("pane.origins")}>{waiting}</Pane> : <AsideCard>{waiting}</AsideCard>;
  }

  const remaining = shown.remaining;
  const currentLine: [ComponentChildren, ComponentChildren] | null = remaining.origin || switching.next.busy ? [t("origins.current"), <CurrentOrigin remaining={remaining} switching={switching} />] : null;
  const current = <KeyValue items={[...(currentLine ? [currentLine] : []), [t("origins.left"), <Text mono>{leftValue(shown) ?? "\u00a0"}</Text>]]} />;
  const nextOrigin = <NextOrigin state={shown} switching={switching} />;
  const spent = <SpentCard state={shown} />;

  if (placement === "aside") {
    return (
      <>
        <AsideCard><Stack gap="sm">{current}{nextOrigin}</Stack></AsideCard>
        {spent}
      </>
    );
  }
  return (
    <Pane title={t("pane.origins")}>
      {current}
      {nextOrigin}
      {spent}
    </Pane>
  );
}

export function useOriginsSpent(round: number, side: "attack" | "defence"): { spent: boolean; answered: boolean } {
  const state = useResource("/api/rounds/{round_id}/attack/state/", side === "attack" ? { params: { round_id: round } } : null, { refreshOn: { round, kinds: ORIGIN_EVENTS } });
  return {
    spent: state.data?.phase === "running" && state.data.remaining.left === 0,
    answered: side !== "attack" || state.data !== undefined || state.error !== undefined,
  };
}
