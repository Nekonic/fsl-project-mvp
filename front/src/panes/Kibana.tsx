import { useEffect, useMemo, useRef, useState } from "preact/hooks";
import type { ApiError } from "../api/client";
import { useResource, useSession } from "../api/hooks";
import { passes } from "../api/watch";
import { localNow, useSecondsWhile } from "../elapsed";
import { errorText, t } from "../strings";
import { Button, FrameEmpty, Pane, ToolFrame, frameFailed, pageIn } from "../ui";
import { wargameHasCustomers } from "../wargame";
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
export const KIBANA_RELOAD_AFTER_MS = 2_000;
export const KIBANA_GIVE_UP_MS = 90_000;
export const KIBANA_REREAD_EVERY_MS = 10_000;
const KIBANA_PAINTED = '[data-test-subj="discoverDocTable"], [data-test-subj="discoverNoResults"], [data-test-subj="discoverErrorCalloutTitle"]';

function kibanaPainted(frame: HTMLIFrameElement | null): boolean {
  return Boolean(pageIn(frame)?.querySelector(KIBANA_PAINTED));
}

function useKibanaFrame(src: string | undefined) {
  const frame = useRef<HTMLIFrameElement>(null);
  const [load, setLoad] = useState(0);
  const [asked, setAsked] = useState(0);
  const [state, setState] = useState<"opening" | "painted" | "unreachable">("opening");
  useEffect(() => {
    setState("opening");
    if (!src) return undefined;
    const began = localNow();
    let failedAt: number | undefined;
    const timer = setInterval(() => {
      const now = localNow();
      if (kibanaPainted(frame.current)) {
        setState("painted");
        clearInterval(timer);
      } else if (now - began > KIBANA_GIVE_UP_MS) {
        setState("unreachable");
      } else if (!frameFailed(frame.current)) {
        failedAt = undefined;
      } else {
        failedAt ??= now;
        if (now - failedAt < KIBANA_RELOAD_AFTER_MS) return;
        failedAt = undefined;
        setLoad((was) => was + 1);
      }
    }, KIBANA_CHECK_EVERY_MS);
    return () => clearInterval(timer);
  }, [src, asked]);
  const openAgain = () => {
    setLoad((was) => was + 1);
    setAsked((was) => was + 1);
  };
  return { frame, load, state, openAgain };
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

function BeforeStart({ opener, wargame }: { opener: string | null; wargame: string }) {
  const readOnRangePage = opener === useSession().me?.user;
  return <>{t("pane.before_start")}{!readOnRangePage && wargameHasCustomers(wargame) && <><br />{t("lobby.mistake_rule")}</>}</>;
}

export function Kibana({ round }: PaneProps) {
  const { shown: played, phase, waiting: beforeStart, error: roundError } = useRoundPhase(round);
  const asking = phase && !beforeStart ? { params: { round_id: round } } : null;
  const space = useResource("/api/rounds/{round_id}/defence/kibana/", asking, { refreshOn: { round, kinds: SPACE_EVENTS } });
  const shown = space.data;
  const address = useAddressOpenedAt(shown?.space_url);
  useRereadWhile(shown ? phase === "ended" : passes(space.error), space.reload);
  const error = shown ? undefined : space.error ?? roundError;
  const { frame, load, state, openAgain } = useKibanaFrame(address);
  const opening = Boolean(asking) && !error && state === "opening";
  const openingFor = useSecondsWhile(opening);
  const waiting = opening ? t("kibana.opening_for", { seconds: openingFor }) : null;
  return (
    <Pane scroll={false}>
      {address
        ? (
          <div class="site-frame-box">
            <ToolFrame key={load} frameRef={frame} class="frame" src={address} title={t("pane.kibana")} />
            {state !== "painted" && (
              <div class="frame-empty site-frame-wait" role="status">
                {state === "unreachable" ? <>{t("kibana.unreachable")} <Button small onClick={openAgain}>{t("kibana.open_again")}</Button></> : waiting}
              </div>
            )}
          </div>
        )
        : <FrameEmpty>{played && beforeStart ? <BeforeStart opener={played.opened_by} wargame={played.wargame} /> : error ? closedLine(error) : waiting}</FrameEmpty>}
    </Pane>
  );
}
