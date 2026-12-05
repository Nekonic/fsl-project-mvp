import { useEffect, useRef, useState } from "preact/hooks";
import { useResource } from "../api/hooks";
import { localNow, useSecondsWhile } from "../elapsed";
import { useRoundOver } from "../console/roundOver";
import { errorText, t } from "../strings";
import { FrameEmpty, Pane } from "../ui";
import { useJudgeLine } from "./Score";
import type { PaneProps } from "./types";

const KIBANA_ALREADY_SEEN: Record<string, string> = {
  "discover:docExplorerUpdateCalloutClosed": "true",
  "discover:docExplorerCalloutClosed": "true",
  "data.noDataPopover": "true",
};
const KIBANA_ROOM_FOR_ROWS: Record<string, string> = {
  "discover:sidebarClosed": "true",
  "discover:chartHidden": "true",
};
const KIBANA_LEFT_FROM_BEFORE = ["discover:searchText"];

export function presetKibana(store: Storage | undefined = globalThis.localStorage): void {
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

export function Kibana({ round }: PaneProps) {
  const { over: ended, shown: roundShown, error: roundError } = useRoundOver(round);
  const asking = roundShown?.phase === "running" && !ended ? { params: { round_id: round } } : null;
  const space = useResource("/api/rounds/{round_id}/defence/kibana/", asking, { refreshOn: { round, kinds: SPACE_EVENTS } });
  const shown = ended || space.error ? undefined : space.data;
  if (shown) presetKibana();
  const failure = ended ? undefined : space.error ?? roundError;
  const shownError = failure && !failure.has("round_closed") ? failure : undefined;
  const judgeLine = useJudgeLine(roundShown?.judge_at, ended);
  const beforeStart = !ended && (roundShown?.phase === "created" || roundShown?.phase === "starting");
  const frame = useRef<HTMLIFrameElement>(null);
  const painted = useKibanaPainted(frame, shown?.space_url);
  const opening = !ended && !shownError && roundShown?.phase === "running" && !painted;
  const openingFor = useSecondsWhile(opening);
  const waiting = opening ? t("r56.kibana.opening_for", { seconds: openingFor }) : null;
  const line = shownError ? errorText(shownError) : beforeStart ? t("r43.kibana.before_start") : ended ? judgeLine : waiting;
  return (
    <Pane scroll={false} title={ended ? t("pane.kibana") : undefined}>
      {shown
        ? (
          <div class="site-frame-box">
            <iframe ref={frame} class="frame" src={shown.space_url} title={t("pane.kibana")} />
            {waiting && <div class="frame-empty site-frame-wait" role="status">{waiting}</div>}
          </div>
        )
        : <FrameEmpty>{line}</FrameEmpty>}
    </Pane>
  );
}
