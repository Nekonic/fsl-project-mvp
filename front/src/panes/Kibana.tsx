import { useResource } from "../api/hooks";
import { useRoundOver } from "../console/roundOver";
import { errorText, t } from "../strings";
import { Frame, FrameEmpty, Pane } from "../ui";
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
  const line = shownError ? errorText(shownError) : beforeStart ? t("r43.kibana.before_start") : ended ? judgeLine : null;
  return (
    <Pane scroll={false} title={ended ? t("pane.kibana") : undefined}>
      {shown
        ? <Frame src={shown.space_url} title={t("pane.kibana")} />
        : <FrameEmpty>{line}</FrameEmpty>}
    </Pane>
  );
}
