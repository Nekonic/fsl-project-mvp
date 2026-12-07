import type { FunctionComponent } from "preact";
import { AttackCases } from "./AttackCases";
import { Origins } from "./Origins";
import { Kibana } from "./Kibana";
import { Loot } from "./Loot";
import { MapPane } from "./Map";
import { Site } from "./Site";
import { TerminalDefence, TerminalKali } from "./Terminal";
import type { PaneProps } from "./types";

export const panes = {
  kibana: Kibana,
  terminal_kali: TerminalKali,
  terminal_defence: TerminalDefence,
  site: Site,
  map: MapPane,
  loot: Loot,
  origins: Origins,
  cases: AttackCases,
} satisfies Record<string, FunctionComponent<PaneProps>>;

export type PaneId = keyof typeof panes;

export function isPaneId(id: string): id is PaneId {
  return Object.prototype.hasOwnProperty.call(panes, id);
}
