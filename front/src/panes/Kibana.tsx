import { useResource } from "../api/hooks";
import { useRoundOver } from "../console/roundOver";
import { errorText, t } from "../strings";
import { Frame, FrameEmpty, Pane } from "../ui";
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

const ROUND_EVENTS = ["round.started", "round.ended"];
const SPACE_EVENTS = ["round.started"];

export function Kibana({ round }: PaneProps) {
  const state = useResource("/api/rounds/{round_id}/defence/state/", { params: { round_id: round } }, { refreshOn: { round, kinds: ROUND_EVENTS } });
  const { over } = useRoundOver(round);
  const ended = state.data?.phase === "ended" || over;
  const asking = state.data?.phase === "running" ? { params: { round_id: round } } : null;
  const space = useResource("/api/rounds/{round_id}/defence/kibana/", asking, { refreshOn: { round, kinds: SPACE_EVENTS } });
  const shown = ended || space.error ? undefined : space.data;
  if (shown) presetKibana();
  const closed = ended || space.error?.has("round_closed") === true;
  if (closed) return <Pane scroll={false}><FrameEmpty title={t("pane.kibana")}>{t("r35.kibana.ended")}</FrameEmpty></Pane>;
  return (
    <Pane scroll={false}>
      {shown
        ? <Frame src={shown.space_url} title={t("pane.kibana")} />
        : state.data && state.data.phase !== "running" ? <FrameEmpty />
        : <FrameEmpty title={t("pane.kibana")}>{space.error ? errorText(space.error) : state.error ? errorText(state.error) : t("common.loading")}</FrameEmpty>}
    </Pane>
  );
}
