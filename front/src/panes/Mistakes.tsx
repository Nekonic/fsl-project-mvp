import type { Schemas } from "../api/client";
import { clock, count } from "../format";
import { t } from "../strings";

export const ADDRESSES_SHOWN = 3;

export function addressList(addresses: string[]): string {
  if (addresses.length <= ADDRESSES_SHOWN) return addresses.join(", ");
  return t("addresses.folded", { shown: addresses.slice(0, ADDRESSES_SHOWN).join(", "), rest: count(addresses.length - ADDRESSES_SHOWN) });
}

type MistakeMade = Schemas["MistakeMade"];

export function mistakeText(one: MistakeMade): string {
  const engine = t(one.engine === "waf" ? "mistakes.engine.waf" : "mistakes.engine.ids");
  return t("mistakes.customer_refused", { engine, addresses: addressList(one.addresses) });
}

export interface MistakeLine {
  line: string;
}

export function mistakeLines(made: MistakeMade[]): MistakeLine[] {
  return made.map((one, at) => ({ line: `${at + 1}. ${clock(one.at)} ${mistakeText(one)}` }));
}
