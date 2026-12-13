import { useEffect, useState } from "preact/hooks";
import { useEvents, useResource } from "../api/hooks";
import { serverNow } from "../api/serverClock";
import { api, type Schemas } from "../api/client";
import type { RoundEvent } from "../api/follow";
import { rememberEndReason, rememberRound, rememberedEndReason, rememberedRound } from "../roundMemory";

type RoundShown = Schemas["RoundShown"];

export const ROUND_ENDING = "round.ending";
const END_EVENTS = [ROUND_ENDING, "round.ended"];
const OVER_EVENTS = ["round.started", ...END_EVENTS];

function rememberedFrom(round: number, events: RoundEvent[]): void {
  const reason = events[events.length - 1]?.body?.reason;
  if (typeof reason === "string" && reason) rememberEndReason(round, reason);
}

export function useEndReasonHeard(round: number): void {
  useEvents(round, END_EVENTS, (events) => rememberedFrom(round, events));
  useEffect(() => {
    let mounted = true;
    api.get("/api/rounds/{round_id}/events/", { params: { round_id: round }, query: { kinds: END_EVENTS.join(",") } })
      .then((page) => {
        if (mounted && page?.events?.length) rememberedFrom(round, page.events);
      })
      .catch(() => undefined);
    return () => {
      mounted = false;
    };
  }, [round]);
}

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

function usePastEnd(endsAt: string | null | undefined, onPassed: () => void): number {
  const [, setPassed] = useState(0);
  useEffect(() => {
    if (!endsAt) return undefined;
    const wait = Date.parse(endsAt) - serverNow();
    if (!(wait > 0)) return undefined;
    const timer = setTimeout(() => {
      setPassed((was) => was + 1);
      onPassed();
    }, wait + 50);
    return () => clearTimeout(timer);
  }, [endsAt, onPassed]);
  return serverNow();
}

export function useRoundOver(round: number) {
  useEndReasonHeard(round);
  const read = useResource("/api/rounds/{round_id}/", { params: { round_id: round } }, { refreshOn: { round, kinds: OVER_EVENTS } });
  rememberRound(read.data);
  const shown = read.data ?? rememberedRound(round);
  const now = usePastEnd(shown?.phase === "running" ? shown.ends_at : null, read.reload);
  const reason = endReasonOf(shown, round);
  return { shown, over: isOver(shown, now, Boolean(rememberedEndReason(round))), ended: shown?.phase === "ended", reason, error: read.data ? undefined : read.error };
}
