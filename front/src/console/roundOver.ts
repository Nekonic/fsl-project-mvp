import { useEffect, useState } from "preact/hooks";
import { useResource } from "../api/hooks";
import type { Schemas } from "../api/client";
import { rememberRound, rememberedEndReason, rememberedRound } from "../roundMemory";

type RoundShown = Schemas["RoundShown"];

const OVER_EVENTS = ["round.started", "round.ended"];

export function pastEndsAt(shown: Pick<RoundShown, "phase" | "ends_at"> | undefined, now: number): boolean {
  return Boolean(shown && shown.phase === "running" && shown.ends_at && Date.parse(shown.ends_at) <= now);
}

export function isOver(shown: Pick<RoundShown, "phase" | "ends_at" | "ending"> | undefined, now: number, reasonKnown: boolean): boolean {
  if (!shown) return reasonKnown;
  return shown.phase === "ended" || shown.ending || pastEndsAt(shown, now) || (shown.phase === "running" && reasonKnown);
}

export function endReasonOf(shown: Pick<RoundShown, "end_reason"> | undefined, round: number): string {
  return shown?.end_reason || rememberedEndReason(round) || "";
}

function usePastEnd(endsAt: string | null | undefined): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!endsAt) return undefined;
    const wait = Date.parse(endsAt) - Date.now();
    if (!(wait > 0)) return undefined;
    const timer = setTimeout(() => setNow(Date.now()), wait + 50);
    return () => clearTimeout(timer);
  }, [endsAt]);
  return now;
}

export function useRoundOver(round: number) {
  const read = useResource("/api/rounds/{round_id}/", { params: { round_id: round } }, { refreshOn: { round, kinds: OVER_EVENTS } });
  rememberRound(read.data);
  const shown = read.data ?? rememberedRound(round);
  const now = usePastEnd(shown?.phase === "running" ? shown.ends_at : null);
  const reason = endReasonOf(shown, round);
  return { shown, over: isOver(shown, Math.max(now, Date.now()), Boolean(rememberedEndReason(round))), ended: shown?.phase === "ended", reason, error: read.data ? undefined : read.error };
}
