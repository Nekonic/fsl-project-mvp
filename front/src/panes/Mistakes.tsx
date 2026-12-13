import type { Schemas } from "../api/client";
import { clock, count } from "../format";
import { t } from "../strings";

export const ADDRESSES_SHOWN = 3;

export function addressList(addresses: string[]): string {
  if (addresses.length <= ADDRESSES_SHOWN) return addresses.join(", ");
  return t("addresses.folded", { shown: addresses.slice(0, ADDRESSES_SHOWN).join(", "), rest: count(addresses.length - ADDRESSES_SHOWN) });
}

type MistakeMade = Schemas["MistakeMade"];

type MistakeKind = MistakeMade["kinds"][number];

export function mistakeText(one: MistakeMade, kind: MistakeKind): string {
  const engine = t(one.engine === "waf" ? "mistakes.engine.waf" : "mistakes.engine.ids");
  if (kind === "replay_refused") return t("mistakes.replay_refused", { engine, requests: addressList(one.requests) });
  if (kind === "customer_denied") return t("mistakes.customer_denied", { engine, addresses: addressList(one.addresses) });
  return t("mistakes.customer_refused", { engine, addresses: addressList(one.addresses) });
}

export interface MistakeLine {
  line: string;
}

export function mistakeLines(made: MistakeMade[]): MistakeLine[] {
  return made.flatMap((one, at) => one.kinds.map((kind) => ({ line: `${at + 1}. ${clock(one.at)} ${mistakeText(one, kind)}` })));
}
