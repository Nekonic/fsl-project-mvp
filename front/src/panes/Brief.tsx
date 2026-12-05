import { useResource } from "../api/hooks";
import { useDockTitle } from "../console/dockTitle";
import { rememberMatchup, rememberRound, rememberedMatchup, roundGlimpse } from "../roundMemory";
import { wargameAbout, wargameLead, wargameName } from "../wargame";
import { playsTheWargame } from "../pages/roundText";
import { t } from "../strings";
import { ErrorNotice, KeyValue, Loading, Pane, Stack, Text, Written } from "../ui";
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
      {problem.body.trim() && <Written text={problem.body} />}
    </Stack>
  );
}

export function Brief({ round, side, placement }: PaneProps) {
  const state = useResource(STATE_PATH[side], { params: { round_id: round } });
  const detail = useResource("/api/rounds/{round_id}/", { params: { round_id: round } });
  rememberRound(detail.data);
  rememberMatchup(round, state.data?.matchup ?? detail.data?.matchup);
  const matchup = state.data?.matchup ?? detail.data?.matchup ?? rememberedMatchup(round);
  const titleKnown = state.data !== undefined || matchup !== undefined;
  const pvp = playsTheWargame(matchup);
  const wargame = detail.data?.wargame ?? roundGlimpse(round)?.wargame;
  const brief = pvp
    ? (wargame ? { title: wargameName(wargame), summary: "", body: wargameAbout(wargame) || wargameLead(wargame) } : undefined)
    : state.data?.brief;
  const error = state.error ?? detail.error;
  const address = state.data && "target" in state.data ? state.data.target.public_url : "";
  const text = brief
    ? <ProblemText problem={brief} />
    : error ? <ErrorNotice error={error} /> : <Loading>{t("common.loading")}</Loading>;
  const shown = address
    ? <Stack gap="sm"><KeyValue items={[[t("home.target"), <Text mono>{address}</Text>]]} />{text}</Stack>
    : text;
  const title = titleKnown ? t(pvp ? "pane.brief_pvp" : "pane.brief") : "\u00a0";
  useDockTitle(title, brief?.title);
  if (placement === "main") return <Pane title={title} meta={brief?.title}>{shown}</Pane>;
  return shown;
}
