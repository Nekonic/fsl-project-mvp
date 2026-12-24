import type { FunctionComponent } from "preact";
import { Origins } from "./Origins";
import { Kibana } from "./Kibana";
import { Loot } from "./Loot";
import { MapPane } from "./Map";
import { Site } from "./Site";
import { TerminalIds, TerminalKali, TerminalWaf } from "./Terminal";
import type { PaneProps } from "./types";

export const panes = {
  kibana: Kibana,
  terminal_kali: TerminalKali,
  terminal_waf: TerminalWaf,
  terminal_ids: TerminalIds,
  site: Site,
  map: MapPane,
  loot: Loot,
  origins: Origins,
} satisfies Record<string, FunctionComponent<PaneProps>>;

export type PaneId = keyof typeof panes;

export function isPaneId(id: string): id is PaneId {
  return Object.prototype.hasOwnProperty.call(panes, id);
}
