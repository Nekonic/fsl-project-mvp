import { useEffect } from "preact/hooks";
import { useEvents } from "../api/hooks";
import { api, type Schemas } from "../api/client";
import type { RoundEvent } from "../api/follow";
import { rememberEndReason } from "../roundMemory";

type RoundShown = Schemas["RoundShown"];

export const ROUND_ENDING = "round.ending";
const END_EVENTS = [ROUND_ENDING, "round.ended"];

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

function pastEndsAt(shown: Pick<RoundShown, "phase" | "ends_at"> | undefined, now: number): boolean {
  return Boolean(shown && shown.phase === "running" && shown.ends_at && Date.parse(shown.ends_at) <= now);
}

export function isOver(shown: Pick<RoundShown, "phase" | "ends_at" | "ending"> | undefined, now: number, reasonKnown: boolean): boolean {
  if (!shown) return reasonKnown;
  return shown.phase === "ended" || shown.ending || pastEndsAt(shown, now) || (shown.phase === "running" && reasonKnown);
}
