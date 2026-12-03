import { useResource } from "../api/hooks";
import { useDockTitle } from "../console/dockTitle";
import { wargameLead, wargameName } from "../wargame";
import { t } from "../strings";
import { ErrorNotice, KeyValue, Linked, Loading, Pane, Prose, Stack, Text } from "../ui";
import type { PaneProps } from "./types";

export interface ProblemWords {
  title: string;
  summary: string;
  body: string;
}

const STATE_PATH = {
  attack: "/api/rounds/{round_id}/attack/state/",
  defence: "/api/rounds/{round_id}/defence/state/",
} as const;

export function ProblemText({ problem }: { problem: ProblemWords }) {
  return (
    <Stack gap="sm">
      {problem.summary && <Text strong tone="heading">{problem.summary}</Text>}
      {problem.body.trim() && <Prose><Linked text={problem.body} /></Prose>}
    </Stack>
  );
}

export function Brief({ round, side, placement }: PaneProps) {
  const state = useResource(STATE_PATH[side], { params: { round_id: round } });
  const pvp = state.data?.matchup === "pvp";
  const detail = useResource("/api/rounds/{round_id}/", pvp ? { params: { round_id: round } } : null);
  const wargame = detail.data?.wargame;
  const brief = pvp
    ? (wargame ? { title: wargameName(wargame), summary: t("matchup.pvp"), body: wargameLead(wargame) } : undefined)
    : state.data?.brief;
  const error = state.error ?? detail.error;
  const address = side === "defence" && state.data && "target" in state.data ? state.data.target.public_url : "";
  const text = brief
    ? <ProblemText problem={brief} />
    : error ? <ErrorNotice error={error} /> : <Loading>{t("common.loading")}</Loading>;
  const shown = address
    ? <Stack gap="sm"><KeyValue items={[[t("home.target"), <Text mono>{address}</Text>]]} />{text}</Stack>
    : text;
  const title = t(pvp ? "pane.brief_pvp" : "pane.brief");
  useDockTitle(title, brief?.title);
  if (placement === "main") return <Pane title={title} meta={brief?.title}>{shown}</Pane>;
  return shown;
}
