import type { Schemas } from "../api/client";
import { clock } from "../format";
import { t } from "../strings";
import { Banner } from "../ui";

type Mistakes = Schemas["Mistakes"];
type MistakeMade = Omit<Schemas["MistakeMade"], "test"> & { test?: number | null };

function kindText(one: MistakeMade, kind: MistakeMade["kinds"][number]): string {
  const engine = t(one.engine === "waf" ? "mistakes.engine.waf" : "mistakes.engine.ids");
  if (kind === "customer_denied") return t("mistakes.customer_denied", { engine, addresses: one.addresses.join(", ") });
  return t(one.engine === "waf" ? "mistakes.benign_refused.waf" : "mistakes.benign_refused.ids",
    { cases: one.cases.map((row) => row.title).join(", ") });
}

export function mistakeText(one: MistakeMade): string {
  return one.kinds.map((kind) => kindText(one, kind)).join(t("mistakes.and"));
}

export function mistakeLines(made: MistakeMade[]): string[] {
  return made.map((one, at) => `${at + 1}. ${clock(one.at)} ${mistakeText(one)}`);
}

export function MistakesLine({ mistakes }: { mistakes: Mistakes }) {
  if (!mistakes.counted) return null;
  return <Banner tone={mistakes.left <= 1 ? "danger" : "plain"} oneLine title={t("mistakes.left", { left: mistakes.left, allowed: mistakes.allowed })} />;
}
