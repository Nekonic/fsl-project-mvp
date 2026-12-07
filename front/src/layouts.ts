import type { IconName } from "./ui";
import type { StringKey } from "./strings";
import type { PaneId } from "./panes/registry";
import type { Side } from "./panes/types";

export interface RailEntry {
  pane: PaneId;
  label: StringKey;
  icon: IconName;
  reserved?: boolean;
  staff?: boolean;
  side?: Side;
}

export interface ConsoleSpec {
  side: Side;
  rail: RailEntry[];
}

const kibana: RailEntry = { pane: "kibana", label: "pane.kibana", icon: "search" };
const map: RailEntry = { pane: "map", label: "pane.map", icon: "map" };
const terminalDefence: RailEntry = { pane: "terminal_defence", label: "pane.terminal_defence", icon: "terminal" };
const terminalKali: RailEntry = { pane: "terminal_kali", label: "pane.terminal_kali", icon: "terminal" };
const site: RailEntry = { pane: "site", label: "pane.site", icon: "globe" };
const origins: RailEntry = { pane: "origins", label: "pane.origins", icon: "pin" };
const loot: RailEntry = { pane: "loot", label: "pane.loot", icon: "upload" };
const cases: RailEntry = { pane: "cases", label: "pane.cases", icon: "code", staff: true };

export function sideOf(entry: RailEntry | undefined, fallback: Side): Side {
  return entry?.side ?? fallback;
}

export const layouts: Record<Side | "sandbox", ConsoleSpec> = {
  attack: {
    side: "attack",
    rail: [terminalKali, site, origins, loot, cases],
  },
  defence: {
    side: "defence",
    rail: [kibana, map, terminalDefence],
  },
  sandbox: {
    side: "defence",
    rail: [
      ...[kibana, map, terminalDefence].map((entry) => ({ ...entry, side: "defence" as const })),
      ...[terminalKali, site, origins, loot, cases].map((entry) => ({ ...entry, side: "attack" as const })),
    ],
  },
};

export const SANDBOX_OPENS: Record<Side, PaneId> = { attack: "terminal_kali", defence: "kibana" };
