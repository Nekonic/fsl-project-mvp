import { useResource } from "../api/hooks";
import type { ApiError } from "../api/client";
import { rememberMatchup, rememberRound, rememberedMatchup, roundGlimpse } from "../roundMemory";
import { wargameAbout, wargameLead, wargameName } from "../wargame";
import { playsTheWargame } from "../pages/roundText";
import { Stack, Text, Written } from "../ui";
import type { Side } from "./types";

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

export interface RoundBrief {
  problem?: ProblemWords;
  address: string;
  error?: ApiError;
}

export function useRoundBrief(round: number, side: Side): RoundBrief {
  const state = useResource(STATE_PATH[side], { params: { round_id: round } });
  const detail = useResource("/api/rounds/{round_id}/", { params: { round_id: round } });
  rememberRound(detail.data);
  rememberMatchup(round, state.data?.matchup ?? detail.data?.matchup);
  const matchup = state.data?.matchup ?? detail.data?.matchup ?? rememberedMatchup(round);
  const wargame = detail.data?.wargame ?? roundGlimpse(round)?.wargame;
  const problem = playsTheWargame(matchup)
    ? (wargame ? { title: wargameName(wargame), summary: wargameLead(wargame), body: wargameAbout(wargame) } : undefined)
    : state.data?.brief;
  const address = state.data && "target" in state.data ? state.data.target.public_url : "";
  return { problem, address, error: state.error ?? detail.error };
}
