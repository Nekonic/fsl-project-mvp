import { useResource } from "../api/hooks";
import { rememberRound, rememberedRound } from "../roundMemory";

const PHASE_EVENTS = ["round.started", "round.ended"];

export function useRoundPhase(round: number) {
  const read = useResource("/api/rounds/{round_id}/", { params: { round_id: round } }, { refreshOn: { round, kinds: PHASE_EVENTS } });
  rememberRound(read.data);
  const phase = (read.data ?? rememberedRound(round))?.phase;
  return { phase, waiting: phase === "created" || phase === "starting", error: read.data ? undefined : read.error };
}
