import type { Schemas } from "../api/client";
import { clock, count } from "../format";
import { t } from "../strings";

export const ADDRESSES_SHOWN = 3;

export function addressList(addresses: string[]): string {
  if (addresses.length <= ADDRESSES_SHOWN) return addresses.join(", ");
  return t("addresses.folded", { shown: addresses.slice(0, ADDRESSES_SHOWN).join(", "), rest: count(addresses.length - ADDRESSES_SHOWN) });
}

type MistakeMade = Omit<Schemas["MistakeMade"], "test"> & { test?: number | null };

function kindText(one: MistakeMade, kind: MistakeMade["kinds"][number]): string {
  const engine = t(one.engine === "waf" ? "mistakes.engine.waf" : "mistakes.engine.ids");
  if (kind === "customer_refused") return t("mistakes.customer_refused", { engine, addresses: addressList(one.addresses) });
  if (kind === "customer_denied") return t("mistakes.customer_denied", { engine, addresses: addressList(one.addresses) });
  return t(one.engine === "waf" ? "mistakes.benign_refused.waf" : "mistakes.benign_refused.ids", { count: one.cases.length });
}

export function mistakeText(one: MistakeMade): string {
  return one.kinds.map((kind) => kindText(one, kind)).join(t("mistakes.and"));
}

export interface MistakeLine {
  line: string;
  requests: string[];
}

export function mistakeLines(made: MistakeMade[]): MistakeLine[] {
  return made.map((one, at) => ({
    line: `${at + 1}. ${clock(one.at)} ${mistakeText(one)}`,
    requests: one.kinds.includes("benign_refused") ? one.cases.map((row) => row.title || row.case) : [],
  }));
}
