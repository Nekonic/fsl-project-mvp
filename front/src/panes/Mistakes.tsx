import type { Schemas } from "../api/client";
import { clock, count } from "../format";
import { t, tFor } from "../strings";

export const ADDRESSES_SHOWN = 3;

function addressList(addresses: string[]): string {
  if (addresses.length <= ADDRESSES_SHOWN) return addresses.join(", ");
  return t("addresses.folded", { shown: addresses.slice(0, ADDRESSES_SHOWN).join(", "), rest: count(addresses.length - ADDRESSES_SHOWN) });
}

type MistakeMade = Schemas["MistakeMade"];

type MistakeKind = MistakeMade["kinds"][number];

export function mistakeText(one: MistakeMade, kind: MistakeKind): string {
  if (one.engine === "ids") return t("mistakes.ids_alerted");
  const refused = kind === "replay_refused" ? one.requests : one.addresses;
  return [tFor("mistakes", kind), addressList(refused)].filter(Boolean).join(": ");
}

export interface MistakeLine {
  line: string;
}

export function mistakeLines(made: MistakeMade[]): MistakeLine[] {
  return made.map((one, at) => ({ line: `${at + 1}. ${clock(one.at)} ${one.kinds.map((kind) => mistakeText(one, kind)).join(" / ")}` }));
}
