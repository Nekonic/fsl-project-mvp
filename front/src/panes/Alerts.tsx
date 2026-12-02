import { useCallback, useEffect, useRef, useState } from "preact/hooks";
import { api, ApiError, type Schemas } from "../api/client";
import { useEvents, useResource } from "../api/hooks";
import { usePhoneWide } from "../console/AsideDock";
import { clock, clockSeconds, count } from "../format";
import { t, tFor } from "../strings";
import { Badge, Button, ErrorNotice, Field, Filters, Form, Input, Loading, Pane, PaneSection, Select, Table, Text, usePaneShown, type Column } from "../ui";
import { useRoundEnded } from "./RuleBench";
import type { Engine } from "./RuleVersions";
import type { PaneProps } from "./types";

type Alert = Schemas["Alert"];
type TrafficOrigin = Schemas["TrafficOrigin"];
type EngineFilter = "" | Engine;

interface AlertFilter {
  engine: EngineFilter;
  rule: string;
  src: string;
}

const NO_FILTER: AlertFilter = { engine: "", rule: "", src: "" };
const ALERT_EVENTS = ["alert.seen"];
const COUNT_EVENTS = ["alert.seen", "round.ended"];
const ORIGIN_REFUSED = "origin.refused";
const TRAFFIC_EVENTS = [...COUNT_EVENTS, ORIGIN_REFUSED];

const ENGINE_OPTIONS = [
  { value: "", label: t("alerts.engine.all") },
  { value: "ids", label: t("engine.ids") },
  { value: "waf", label: t("engine.waf") },
];

const NEWEST = 0;
export const PHONE_ALERTS_SHOWN = 20;

function queryOf(filter: AlertFilter, before: number) {
  return {
    before,
    ...(filter.engine ? { engine: filter.engine } : {}),
    ...(filter.rule.trim() ? { rule: filter.rule.trim() } : {}),
    ...(filter.src.trim() ? { src: filter.src.trim() } : {}),
  };
}

export function filtering(filter: AlertFilter): boolean {
  return Boolean(filter.engine || filter.rule.trim() || filter.src.trim());
}

export function newestFirst(shown: Alert[], newest: Alert[]): { alerts: Alert[]; joined: boolean } {
  const known = shown.length ? Math.max(...shown.map((one) => one.id)) : 0;
  const reaches = newest.length === 0 || Math.min(...newest.map((one) => one.id)) <= known;
  const kept = reaches ? new Map(shown.map((one) => [one.id, one])) : new Map<number, Alert>();
  newest.forEach((one) => kept.set(one.id, one));
  return { alerts: [...kept.values()].sort((a, b) => b.id - a.id), joined: reaches };
}

export function useAlertFeed(round: number, filter: AlertFilter) {
  const [alerts, setAlerts] = useState<Alert[]>([]);
  const [error, setError] = useState<ApiError | undefined>(undefined);
  const [loading, setLoading] = useState(true);
  const [more, setMore] = useState(false);
  const [total, setTotal] = useState<number | undefined>(undefined);
  const shown = useRef<Alert[]>([]);
  const oldest = useRef(NEWEST);
  const asked = useRef(0);

  const fetchPage = useCallback(async (older: boolean, fresh: boolean) => {
    const ask = fresh ? ++asked.current : asked.current;
    if (fresh) {
      shown.current = [];
      oldest.current = NEWEST;
    }
    setLoading(true);
    try {
      const said = await api.get("/api/rounds/{round_id}/defence/alerts/", {
        params: { round_id: round }, query: queryOf(filter, older ? oldest.current : NEWEST),
      });
      if (ask !== asked.current) return;
      if (older) {
        shown.current = [...shown.current, ...said.alerts.filter((one) => !shown.current.some((was) => was.id === one.id))];
        oldest.current = said.next;
        setMore(said.more);
      } else {
        const merged = newestFirst(shown.current, said.alerts);
        shown.current = merged.alerts;
        if (!merged.joined || oldest.current === NEWEST) {
          oldest.current = said.next;
          setMore(said.more);
        }
      }
      setAlerts(shown.current);
      setTotal(said.total);
      setError(undefined);
    } catch (failed) {
      if (ask === asked.current) setError(failed instanceof ApiError ? failed : new ApiError(0, [{ path: "", code: "network" }]));
    } finally {
      if (ask === asked.current) setLoading(false);
    }
  }, [round, filter]);

  useEffect(() => {
    void fetchPage(false, true);
  }, [fetchPage]);

  useEvents(round, ALERT_EVENTS, () => void fetchPage(false, false));

  return { alerts, error, loading, more, total, loadMore: () => void fetchPage(true, false) };
}

const HTTP_STATUS = /^\d{3}$/;

export function refusedRequest(row: Alert): string | null {
  const refused = row.engine === "waf" && HTTP_STATUS.test(row.rule) && row.signature.startsWith(`${row.rule} `);
  return refused ? row.signature.slice(row.rule.length + 1) : null;
}

export const URI_SHOWN = 80;

export function UriCell({ uri }: { uri: string }) {
  if (uri.length <= URI_SHOWN) return <Text mono small>{uri}</Text>;
  return (
    <details class="long-uri">
      <summary><Text mono small>{`${uri.slice(0, URI_SHOWN)}…`}</Text> <Text tone="muted" small>{t("alerts.uri_full", { length: count(uri.length) })}</Text></summary>
      <Text mono small>{uri}</Text>
    </details>
  );
}

const ALERT_COLUMNS: Column<Alert>[] = [
  { key: "time", label: t("col.time"), kind: "mono", cell: (row) => clockSeconds(row.time) },
  { key: "engine", label: t("col.engine"), cell: (row) => <Badge tone={row.engine === "ids" ? "info" : "neutral"}>{tFor("engine", row.engine)}</Badge> },
  { key: "rule", label: t("alerts.col.rule"), kind: "mono", cell: (row) => (refusedRequest(row) === null ? row.rule : t("alerts.access_refused", { status: row.rule })) },
  { key: "signature", label: t("alerts.col.signature"), kind: "wrap", cell: (row) => refusedRequest(row) ?? row.signature },
  { key: "src", label: t("col.origin_ip"), kind: "mono", cell: (row) => row.src_ip ?? <Text tone="faint">—</Text> },
  { key: "uri", label: t("alerts.col.uri"), kind: "break", cell: (row) => <UriCell uri={row.uri} /> },
  { key: "blocked", label: t("col.blocked"), cell: (row) => (row.blocked ? <Badge tone="danger">{t("alerts.blocked")}</Badge> : <Text tone="faint">—</Text>) },
];

const TRAFFIC_COLUMNS: Column<TrafficOrigin>[] = [
  { key: "ip", label: t("col.origin_ip"), kind: "mono", cell: (row) => row.ip },
  { key: "requests", label: t("traffic.col.requests"), kind: "num", cell: (row) => count(row.requests) },
  { key: "refused", label: t("col.blocked"), kind: "num", cell: (row) => count(row.refused) },
  { key: "last", label: t("traffic.col.last_at"), kind: "num", cell: (row) => clock(row.last_at) },
  { key: "spent", label: t("traffic.col.spent"), cell: (row) => (row.spent_by ? <Badge tone="ok">{tFor("traffic.spent_by", row.spent_by)}</Badge> : <Text tone="faint">—</Text>) },
];

const SETTLE_MARGIN_MS = 1000;

export function useSettledRead(reload: () => void, settleSeconds: number | undefined): () => void {
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const settle = useRef(settleSeconds);
  settle.current = settleSeconds;
  useEffect(() => () => clearTimeout(timer.current), []);
  return useCallback(() => {
    if (settle.current === undefined || timer.current !== undefined) return;
    timer.current = setTimeout(() => {
      timer.current = undefined;
      reload();
    }, settle.current * 1000 + SETTLE_MARGIN_MS);
  }, [reload]);
}

export const TRAFFIC_READ_EVERY_MS = 20_000;

function usePageVisible(): boolean {
  const [visible, setVisible] = useState(() => document.visibilityState !== "hidden");
  useEffect(() => {
    const follow = () => setVisible(document.visibilityState !== "hidden");
    document.addEventListener("visibilitychange", follow);
    return () => document.removeEventListener("visibilitychange", follow);
  }, []);
  return visible;
}

export function useReadEvery(reload: () => void, everyMs: number, reading: boolean): void {
  const latest = useRef(reload);
  latest.current = reload;
  useEffect(() => {
    if (!reading) return undefined;
    const timer = setInterval(() => latest.current(), everyMs);
    return () => clearInterval(timer);
  }, [reading, everyMs]);
}

function TrafficByOrigin({ round }: { round: number }) {
  const traffic = useResource("/api/rounds/{round_id}/defence/traffic/", { params: { round_id: round } }, { refreshOn: { round, kinds: TRAFFIC_EVENTS } });
  const ended = useRoundEnded(round);
  const shown = usePaneShown();
  const visible = usePageVisible();
  useReadEvery(traffic.reload, TRAFFIC_READ_EVERY_MS, !ended && shown && visible);
  const readOnceSettled = useSettledRead(traffic.reload, traffic.data?.settle_seconds);
  useEvents(round, COUNT_EVENTS, (_events, backlog) => {
    if (!backlog) readOnceSettled();
  });
  const refresh = () => {
    traffic.reload();
    readOnceSettled();
  };
  return (
    <PaneSection title={t("traffic.title")} ruled actions={<Button small onClick={refresh}>{t("alerts.refresh")}</Button>}>
      {traffic.loading && !traffic.data ? <Loading>{t("common.loading")}</Loading>
        : traffic.error ? <ErrorNotice error={traffic.error} />
        : <Table columns={TRAFFIC_COLUMNS} rows={[...(traffic.data?.by_origin ?? [])].sort((a, b) => b.requests - a.requests)} rowKey={(row) => row.ip}
          variant="grid" empty={t("traffic.none")} />}
      <Text tone="muted" small>{t("traffic.spent_lead")}</Text>
    </PaneSection>
  );
}

function AlertTotal({ total, filtered }: { total: number | undefined; filtered: boolean }) {
  if (total === undefined) return null;
  return <>{t(filtered ? "alerts.total_filtered" : "alerts.total")} <Text mono tone="heading" strong>{count(total)}</Text></>;
}

export function Alerts({ round }: PaneProps) {
  const [draft, setDraft] = useState<AlertFilter>(NO_FILTER);
  const [filter, setFilter] = useState<AlertFilter>(NO_FILTER);
  const feed = useAlertFeed(round, filter);
  const phone = usePhoneWide();
  const [phoneShown, setPhoneShown] = useState(PHONE_ALERTS_SHOWN);
  const held = phone && feed.alerts.length > phoneShown;
  const rows = phone ? feed.alerts.slice(0, phoneShown) : feed.alerts;
  const showMore = () => {
    if (phone) setPhoneShown((was) => was + PHONE_ALERTS_SHOWN);
    if (!held) feed.loadMore();
  };

  return (
    <Pane title={t("pane.alerts")} meta={<AlertTotal total={feed.total} filtered={filtering(filter)} />}>
      <Form onSubmit={() => setFilter({ ...draft })}>
        <Filters>
          <Field label={t("col.engine")}>
            <Select value={draft.engine} options={ENGINE_OPTIONS} onValue={(value) => setDraft({ ...draft, engine: value as EngineFilter })} />
          </Field>
          <Field label={t("alerts.col.rule")}>
            <Input mono value={draft.rule} placeholder="9000001" onValue={(value) => setDraft({ ...draft, rule: value })} />
          </Field>
          <Field label={t("col.origin_ip")}>
            <Input mono value={draft.src} placeholder="203.0.113.7" onValue={(value) => setDraft({ ...draft, src: value })} />
          </Field>
          <Button type="submit">{t("alerts.search")}</Button>
        </Filters>
      </Form>
      <PaneSection>
        {feed.error && <ErrorNotice error={feed.error} />}
        {feed.loading && !feed.alerts.length ? <Loading>{t("common.loading")}</Loading>
          : <Table columns={ALERT_COLUMNS} rows={rows} rowKey={(row) => row.id} variant="grid" empty={t("alerts.none")} />}
        {(held || feed.more) && <span><Button small busy={feed.loading && !held} onClick={showMore}>{t("alerts.more")}</Button></span>}
      </PaneSection>
      <TrafficByOrigin round={round} />
    </Pane>
  );
}
