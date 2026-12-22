import { to } from "./links";
import type { StringKey } from "./strings";

export interface NavEntry {
  href: string;
  label: StringKey;
  staffLabel?: StringKey;
  staff: boolean;
}

export const topNav: NavEntry[] = [
  { href: to.records(), label: "nav.records", staffLabel: "nav.records.staff", staff: false },
  { href: to.access(), label: "nav.access", staff: false },
  { href: to.staff(), label: "nav.staff", staff: true },
  { href: to.password(), label: "nav.password", staff: false },
];

export type StaffSection = "nav.staff.wargames" | "nav.staff.users" | "nav.staff.range";

export const staffNav: Array<{ href: string; label: StaffSection }> = [
  { href: to.staffWargames(), label: "nav.staff.wargames" },
  { href: to.staffUsers(), label: "nav.staff.users" },
  { href: to.staffRange(), label: "nav.staff.range" },
];

export const signOutLabel: StringKey = "auth.sign_out";
export const brandLabel: StringKey = "brand";
export const homeCrumb: StringKey = "nav.home";
