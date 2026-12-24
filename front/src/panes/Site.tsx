import { useEffect, useRef, useState } from "preact/hooks";
import { api, type Schemas } from "../api/client";
import { useEvents, useResource, useSession } from "../api/hooks";
import { clockSeconds } from "../format";
import { useSecondsWhile } from "../elapsed";
import { errorText, t } from "../strings";
import { Button, ErrorNotice, FrameEmpty, Input, Pane, PaneHeader, Select, Table, Text, type Column, SiteSplit, SideList, SiteBar, SiteAddress, SiteFrame } from "../ui";
import { useRoundPhase } from "./phase";
import type { PaneProps, Side } from "./types";

type SiteRequest = Schemas["SiteRequest"];

const STATE_PATH = {
  attack: "/api/rounds/{round_id}/attack/state/",
  defence: "/api/rounds/{round_id}/defence/state/",
} as const;

const REQUEST_EVENTS = ["action.sent", "round.started"];

function siteBase(round: number, host: string): string {
  return `/site/${round}/${host}`;
}

function readableAddress(address: string): string {
  try {
    return decodeURI(address);
  } catch {
    return address;
  }
}

function framedRest(round: number, host: string, framePath: string): string {
  const prefix = `/site/${round}/${host}`;
  const rest = framePath.startsWith(prefix) ? framePath.slice(prefix.length) : framePath;
  return rest.startsWith("/") ? rest : `/${rest}`;
}

function shownAddress(round: number, host: string, framePath: string): string {
  return readableAddress(`https://${host}${framedRest(round, host, framePath)}`);
}

export function pathFromAddress(host: string, typed: string): string {
  const text = typed.trim();
  try {
    const path = text === host || text.startsWith(`${host}/`) || text.startsWith(`${host}?`) ? text.slice(host.length) : text;
    const parsed = new URL(text.includes("://") ? text : `https://${host}${/^[/?]/.test(path) ? "" : "/"}${path}`);
    return `${parsed.pathname}${parsed.search}`;
  } catch {
    return "/";
  }
}

function requestPath(url: string): string {
  const scheme = url.indexOf("://");
  if (scheme < 0) return url;
  const slash = url.indexOf("/", scheme + 3);
  return slash < 0 ? "/" : url.slice(slash);
}

function framedPath(frame: HTMLIFrameElement | null): string | null {
  try {
    const shown = frame?.contentWindow?.location;
    return shown && shown.pathname.startsWith("/site/") ? `${shown.pathname}${shown.search}` : null;
  } catch {
    return null;
  }
}

function useTargetHosts(round: number, side: Side) {
  const state = useResource(STATE_PATH[side], { params: { round_id: round } });
  return { hosts: state.data?.target.hosts ?? [], error: state.error };
}

function useSiteRequests(round: number) {
  const first = useResource("/api/rounds/{round_id}/site/requests/", { params: { round_id: round } });
  const [later, setLater] = useState<SiteRequest[]>([]);
  const known = [...later, ...(first.data ?? [])];
  const newest = useRef(0);
  newest.current = known.reduce((most, request) => Math.max(most, request.id), 0);

  useEvents(first.data ? round : null, REQUEST_EVENTS, () => {
    void api.get("/api/rounds/{round_id}/site/requests/", { params: { round_id: round }, query: { after: newest.current } })
      .then((fresh) => {
        if (fresh.length) setLater((was) => [...fresh.filter((request) => !was.some((seen) => seen.id === request.id)), ...was]);
      })
      .catch(() => undefined);
  });

  const rows = [...known].sort((one, other) => other.id - one.id);
  return { rows, error: first.error, loading: first.loading && !first.data };
}

const columns: Column<SiteRequest>[] = [
  { key: "at", label: t("col.time"), kind: "mono", cell: (request) => clockSeconds(request.at) },
  { key: "request", label: t("site.column.request"), kind: "cut", cell: (request) => <Text mono>{`${request.method} ${requestPath(request.url)}`}</Text>, title: (request) => request.url },
  { key: "status", label: t("site.column.status"), kind: "end", cell: (request) => <Text mono>{request.status}</Text> },
];

function RequestList({ round }: { round: number }) {
  const { rows, error, loading } = useSiteRequests(round);
  return (
    <SideList>
      <PaneHeader title={t("site.requests")} />
      {loading
        ? <Text>{t("common.loading")}</Text>
        : error
          ? <ErrorNotice error={error} />
          : <Table variant="compact" columns={columns} rows={rows} rowKey={(request) => request.id} />}
    </SideList>
  );
}

interface AddressBarProps {
  host: string;
  hosts: string[];
  address: string;
  onHost: (host: string) => void;
  onGo: (path: string) => void;
  onReload: () => void;
}

function AddressBar({ host, hosts, address, onHost, onGo, onReload }: AddressBarProps) {
  const [typed, setTyped] = useState(address);
  useEffect(() => setTyped(address), [address]);
  return (
    <SiteBar>
      <Button small label={t("site.reload")} onClick={onReload}>↻</Button>
      {hosts.length > 1 && <Select value={host} options={hosts.map((one) => ({ value: one, label: one }))} onValue={onHost} label={t("site.host")} />}
      <SiteAddress>
        <Input mono value={typed} onValue={setTyped} aria-label={t("site.address")} spellcheck={false}
          onKeyDown={(event) => { if (event.key === "Enter") onGo(pathFromAddress(host, typed)); }} />
      </SiteAddress>
    </SiteBar>
  );
}

export function Site({ round, side }: PaneProps) {
  const { me } = useSession();
  const { phase, waiting: beforeStart } = useRoundPhase(round);
  const { hosts, error } = useTargetHosts(round, side);
  const [chosenHost, setChosenHost] = useState<string | null>(null);
  const host = chosenHost && hosts.includes(chosenHost) ? chosenHost : hosts[0];
  const [path, setPath] = useState("/");
  const [shownPath, setShownPath] = useState<string | null>(null);
  const [loads, setLoads] = useState(0);
  const [loadedAt, setLoadedAt] = useState<number | null>(null);
  const frame = useRef<HTMLIFrameElement>(null);

  const loaded = () => {
    setLoadedAt(loads);
    const shown = framedPath(frame.current);
    if (shown) setShownPath(shown);
  };

  const go = (next: string) => {
    setPath(next);
    setShownPath(null);
    setLoads((was) => was + 1);
  };

  const shut = beforeStart ? t("pane.before_start") : phase === "ended" ? t("site.closed") : undefined;
  const opening = !shut && !error && loadedAt !== loads;
  const openingFor = useSecondsWhile(opening);
  const waiting = opening ? t("site.opening_for", { seconds: openingFor }) : undefined;
  const address = host ? (shownPath ? shownAddress(round, host, shownPath) : readableAddress(`https://${host}${path}`)) : "";
  const reload = () => go(host && shownPath ? framedRest(round, host, shownPath) : path);

  return (
    <Pane scroll={false}>
      {host && <AddressBar host={host} hosts={hosts} address={address} onHost={(next) => { setChosenHost(next); go("/"); }} onGo={go} onReload={reload} />}
      <SiteSplit>
        {host && me && phase === "running"
          ? <SiteFrame key={`${host}-${loads}`} frameRef={frame} src={`${siteBase(round, host)}${path}`} title={t("pane.site")} onLoad={loaded}
            waiting={waiting} />
          : <FrameEmpty>{shut ?? (error ? errorText(error) : waiting)}</FrameEmpty>}
        <RequestList round={round} />
      </SiteSplit>
    </Pane>
  );
}
