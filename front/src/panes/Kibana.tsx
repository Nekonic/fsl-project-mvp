import { useEffect, useMemo, useRef, useState } from "preact/hooks";
import type { ApiError } from "../api/client";
import { useResource } from "../api/hooks";
import { localNow, useSecondsWhile } from "../elapsed";
import { errorText, t } from "../strings";
import { FrameEmpty, Pane, ToolFrame } from "../ui";
import { useRoundPhase } from "./phase";
import type { PaneProps } from "./types";

const KIBANA_ALREADY_SEEN: Record<string, string> = {
  "discover:docExplorerCalloutClosed": "true",
  "data.noDataPopover": "true",
};
const KIBANA_ROOM_FOR_ROWS: Record<string, string> = {
  "discover:sidebarClosed": "true",
  "discover:chartHidden": "true",
};
const KIBANA_LEFT_FROM_BEFORE = ["discover:searchText"];

function presetKibana(store: Storage | undefined = globalThis.localStorage): void {
  try {
    if (!store) return;
    Object.entries(KIBANA_ALREADY_SEEN).forEach(([key, value]) => store.setItem(key, value));
    Object.entries(KIBANA_ROOM_FOR_ROWS).filter(([key]) => store.getItem(key) === null).forEach(([key, value]) => store.setItem(key, value));
    KIBANA_LEFT_FROM_BEFORE.forEach((key) => store.removeItem(key));
  } catch {
    return;
  }
}

const SPACE_EVENTS = ["round.started"];
export const KIBANA_CHECK_EVERY_MS = 300;
export const KIBANA_GIVE_UP_MS = 90_000;
export const KIBANA_REREAD_EVERY_MS = 10_000;
const KIBANA_PAINTED = '[data-test-subj="kibanaChrome"], .kbnAppWrapper, .euiHeader';

export function kibanaPainted(frame: HTMLIFrameElement | null): boolean {
  try {
    return Boolean(frame?.contentDocument?.querySelector(KIBANA_PAINTED));
  } catch {
    return false;
  }
}

function useKibanaPainted(frame: { current: HTMLIFrameElement | null }, src: string | undefined): boolean {
  const [painted, setPainted] = useState(false);
  useEffect(() => {
    setPainted(false);
    if (!src) return undefined;
    const began = localNow();
    const timer = setInterval(() => {
      if (kibanaPainted(frame.current) || localNow() - began > KIBANA_GIVE_UP_MS) {
        setPainted(true);
        clearInterval(timer);
      }
    }, KIBANA_CHECK_EVERY_MS);
    return () => clearInterval(timer);
  }, [frame, src]);
  return painted;
}

function useRereadWhile(open: boolean, reread: () => void): void {
  useEffect(() => {
    if (!open) return undefined;
    const timer = setInterval(reread, KIBANA_REREAD_EVERY_MS);
    return () => clearInterval(timer);
  }, [open, reread]);
}

function useAddressOpenedAt(address: string | undefined): string | undefined {
  const page = address?.split("?")[0];
  return useMemo(() => {
    if (address) presetKibana();
    return address;
  }, [page]);
}

function closedLine(error: ApiError): string {
  if (error.has("allocation_closed")) return t("kibana.closed.range");
  if (error.has("round_closed")) return t("kibana.closed.round");
  return errorText(error);
}

export function Kibana({ round }: PaneProps) {
  const { phase, waiting: beforeStart, error: roundError } = useRoundPhase(round);
  const asking = phase && !beforeStart ? { params: { round_id: round } } : null;
  const space = useResource("/api/rounds/{round_id}/defence/kibana/", asking, { refreshOn: { round, kinds: SPACE_EVENTS } });
  const shown = space.data;
  const address = useAddressOpenedAt(shown?.space_url);
  useRereadWhile(phase === "ended" && Boolean(shown), space.reload);
  const error = shown ? undefined : space.error ?? roundError;
  const frame = useRef<HTMLIFrameElement>(null);
  const painted = useKibanaPainted(frame, address);
  const opening = Boolean(asking) && !error && !painted;
  const openingFor = useSecondsWhile(opening);
  const waiting = opening ? t("kibana.opening_for", { seconds: openingFor }) : null;
  return (
    <Pane scroll={false}>
      {address
        ? (
          <div class="site-frame-box">
            <ToolFrame frameRef={frame} class="frame" src={address} title={t("pane.kibana")} />
            {waiting && <div class="frame-empty site-frame-wait" role="status">{waiting}</div>}
          </div>
        )
        : <FrameEmpty>{beforeStart ? t("pane.before_start") : error ? closedLine(error) : waiting}</FrameEmpty>}
    </Pane>
  );
}
