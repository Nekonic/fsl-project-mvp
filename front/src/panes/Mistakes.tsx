import { useResource } from "../api/hooks";
import type { Schemas } from "../api/client";
import { clock } from "../format";
import { t } from "../strings";
import { Banner, Fold } from "../ui";

type Mistakes = Schemas["Mistakes"];
type MistakeMade = Omit<Schemas["MistakeMade"], "test"> & { test?: number | null };

const MISTAKE_EVENTS = ["defence.mistake", "round.ended"];

function kindText(one: MistakeMade, kind: MistakeMade["kinds"][number]): string {
  const engine = t(one.engine === "waf" ? "mistakes.engine.waf" : "mistakes.engine.ids");
  if (kind === "customer_denied") return t("mistakes.customer_denied", { engine, addresses: one.addresses.join(", ") });
  return t(one.engine === "waf" ? "mistakes.benign_refused.waf" : "mistakes.benign_refused.ids",
    { cases: one.cases.map((row) => row.title).join(", ") });
}

export function mistakeText(one: MistakeMade): string {
  return one.kinds.map((kind) => kindText(one, kind)).join(t("mistakes.and"));
}

function shortKind(one: MistakeMade, kind: MistakeMade["kinds"][number]): string {
  if (kind === "customer_denied") return t("debrief.mistake.customer_denied");
  return t(one.engine === "waf" ? "debrief.mistake.benign_refused" : "debrief.mistake.benign_alerted");
}

export function mistakeShort(one: MistakeMade): string {
  return `${clock(one.at)} ${one.kinds.map((kind) => shortKind(one, kind)).join(t("mistakes.and"))}`;
}

function sameAsBefore(made: MistakeMade[], one: MistakeMade, at: number): boolean {
  const text = mistakeText(one);
  return made.slice(0, at).some((earlier) => mistakeText(earlier) === text);
}

export function mistakeLines(made: MistakeMade[]): string[] {
  return made.map((one, at) => {
    const line = `${at + 1}. ${clock(one.at)} ${mistakeText(one)}`;
    return sameAsBefore(made, one, at) && one.test != null ? `${line} ${t("mistakes.same_text", { test: one.test })}` : line;
  });
}

export function MistakesLine({ mistakes }: { mistakes: Mistakes }) {
  if (!mistakes.counted) return null;
  const last = mistakes.made[mistakes.made.length - 1];
  const detail = last ? t("mistakes.last", { what: mistakeShort(last) }) : t("mistakes.none", { allowed: mistakes.allowed });
  return (
    <Banner tone={mistakes.left <= 1 ? "danger" : "plain"} oneLine
      title={t("mistakes.left", { left: mistakes.left, allowed: mistakes.allowed })} detail={detail}
      more={<Fold lines={[...mistakeLines(mistakes.made), t("mistakes.rule.waf"), t("mistakes.rule.ids"), t("mistakes.rule.customer"), t("mistakes.rule.end", { allowed: mistakes.allowed })]} />} />
  );
}

export function MistakesBanner({ round }: { round: number }) {
  const state = useResource("/api/rounds/{round_id}/defence/state/", { params: { round_id: round } }, { refreshOn: { round, kinds: MISTAKE_EVENTS } });
  if (!state.data?.mistakes) return null;
  return <MistakesLine mistakes={state.data.mistakes} />;
}
