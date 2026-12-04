import type { IconName } from "./ui";
import type { StringKey } from "./strings";
import type { PaneId } from "./panes/registry";
import type { Side } from "./panes/types";

export interface RailEntry {
  pane: PaneId;
  label: StringKey;
  icon: IconName;
  reserved?: boolean;
}

export interface ConsoleSpec {
  side: Side;
  rail: RailEntry[];
  asideLead?: PaneId;
  aside: PaneId[];
  asideHeights: Partial<Record<PaneId, number>>;
}

const kibana: RailEntry = { pane: "kibana", label: "pane.kibana", icon: "search" };
const map: RailEntry = { pane: "map", label: "pane.map", icon: "map" };
const idsRules: RailEntry = { pane: "ids_rules", label: "pane.ids_rules", icon: "rules" };
const waf: RailEntry = { pane: "waf", label: "pane.waf", icon: "shield" };
const terminalDefence: RailEntry = { pane: "terminal_defence", label: "pane.terminal_defence", icon: "terminal" };
const terminalKali: RailEntry = { pane: "terminal_kali", label: "pane.terminal_kali", icon: "terminal" };
const site: RailEntry = { pane: "site", label: "pane.site", icon: "globe" };
const loot: RailEntry = { pane: "loot", label: "pane.loot", icon: "upload" };

const OBJECTIVES_BODY_PX = 226;
const ORIGINS_BODY_PX = 200;
const APPLIED_BODY_PX = 140;
export const APPLIED_LINES_FIT = 3;

export const layouts: Record<Side, ConsoleSpec> = {
  attack: {
    side: "attack",
    rail: [terminalKali, site, loot],
    asideLead: "origins",
    aside: ["brief", "objectives", "cases"],
    asideHeights: { origins: ORIGINS_BODY_PX, objectives: OBJECTIVES_BODY_PX },
  },
  defence: {
    side: "defence",
    rail: [kibana, map, idsRules, waf, terminalDefence],
    asideLead: "objectives",
    aside: ["brief", "applied"],
    asideHeights: { objectives: OBJECTIVES_BODY_PX, applied: APPLIED_BODY_PX },
  },
};
