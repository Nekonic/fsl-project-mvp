import type { IconName } from "./ui";
import type { StringKey } from "./strings";
import type { PaneId } from "./panes/registry";
import type { Side } from "./panes/types";

export interface RailEntry {
  pane: PaneId;
  label: StringKey;
  icon: IconName;
  reserved?: boolean;
  side?: Side;
}

export interface ConsoleSpec {
  side: Side;
  rail: RailEntry[];
}

const kibana: RailEntry = { pane: "kibana", label: "pane.kibana", icon: "search" };
const map: RailEntry = { pane: "map", label: "pane.map", icon: "map" };
const terminalWaf: RailEntry = { pane: "terminal_waf", label: "pane.terminal_waf", icon: "terminal" };
const terminalIds: RailEntry = { pane: "terminal_ids", label: "pane.terminal_ids", icon: "terminal" };
const terminalKali: RailEntry = { pane: "terminal_kali", label: "pane.terminal_kali", icon: "terminal" };
const site: RailEntry = { pane: "site", label: "pane.site", icon: "globe" };
const origins: RailEntry = { pane: "origins", label: "pane.origins", icon: "pin" };
const loot: RailEntry = { pane: "loot", label: "pane.loot", icon: "upload" };

export function sideOf(entry: RailEntry | undefined, fallback: Side): Side {
  return entry?.side ?? fallback;
}

export const layouts: Record<Side | "sandbox", ConsoleSpec> = {
  attack: {
    side: "attack",
    rail: [terminalKali, site, origins, loot],
  },
  defence: {
    side: "defence",
    rail: [kibana, map, terminalWaf, terminalIds],
  },
  sandbox: {
    side: "defence",
    rail: [
      ...[kibana, map, terminalWaf, terminalIds].map((entry) => ({ ...entry, side: "defence" as const })),
      ...[terminalKali, site, origins, loot].map((entry) => ({ ...entry, side: "attack" as const })),
    ],
  },
};

export const SANDBOX_OPENS: Record<Side, PaneId> = { attack: "terminal_kali", defence: "kibana" };
