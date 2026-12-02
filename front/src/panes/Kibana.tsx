import { useEffect, useState } from "preact/hooks";
import { useResource } from "../api/hooks";
import { errorText, t } from "../strings";
import { Frame, FrameEmpty, Notice, Pane } from "../ui";
import type { PaneProps } from "./types";

const KIBANA_ALREADY_SEEN: Record<string, string> = {
  "discover:docExplorerUpdateCalloutClosed": "true",
  "discover:docExplorerCalloutClosed": "true",
  "data.noDataPopover": "true",
};
const KIBANA_LEFT_FROM_BEFORE = ["discover:searchText"];

export function presetKibana(store: Storage | undefined = globalThis.localStorage): void {
  try {
    if (!store) return;
    Object.entries(KIBANA_ALREADY_SEEN).forEach(([key, value]) => store.setItem(key, value));
    KIBANA_LEFT_FROM_BEFORE.forEach((key) => store.removeItem(key));
  } catch {
    return;
  }
}

export const KIBANA_FIRST_OPEN_MS = 25_000;

function useFirstOpening(shown: boolean): boolean {
  const [opening, setOpening] = useState(true);
  useEffect(() => {
    if (!shown) return undefined;
    const timer = setTimeout(() => setOpening(false), KIBANA_FIRST_OPEN_MS);
    return () => clearTimeout(timer);
  }, [shown]);
  return shown && opening;
}

export function Kibana({ round }: PaneProps) {
  const space = useResource("/api/rounds/{round_id}/defence/kibana/", { params: { round_id: round } }, { refreshOn: { round, kinds: ["round.started", "round.ended"] } });
  const shown = space.error ? undefined : space.data;
  if (shown) presetKibana();
  const opening = useFirstOpening(Boolean(shown));
  return (
    <Pane scroll={false}>
      {opening && <Notice inline>{t("kibana.opening")}</Notice>}
      {shown
        ? <Frame src={shown.space_url} title={t("pane.kibana")} />
        : <FrameEmpty title={t("pane.kibana")}>{space.error ? errorText(space.error) : t("common.loading")}</FrameEmpty>}
    </Pane>
  );
}
