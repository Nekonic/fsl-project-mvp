import { matched, type Place } from "../../router";

export const NEW = "new";
export const QUICK = "quick";
export const WARGAME_TABS = ["site", "objectives", "requests", "ids", "missions", "check", "problems"] as const;
export type WargameTab = (typeof WARGAME_TABS)[number];

export interface WargamePlace {
  wargame: string | null;
  tab: WargameTab;
  problem: number | typeof NEW | null;
}

export function wargamePlace(place: Place): WargamePlace {
  const tab = place.search.get("tab");
  const problem = place.search.get("problem") ?? "";
  return {
    wargame: matched("/staff/wargames/:id", place.path)?.id ?? null,
    tab: WARGAME_TABS.find((one) => one === tab) ?? "site",
    problem: problem === NEW ? NEW : /^[1-9]\d*$/.test(problem) ? Number(problem) : null,
  };
}
