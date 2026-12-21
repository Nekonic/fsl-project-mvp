import { useResource } from "./api/hooks";

interface Listed {
  id: string;
  name?: string;
  lead?: string;
  about?: string;
  host?: string;
  customers?: boolean;
}

const known = new Map<string, Listed>();

export function forgetWargames(): void {
  known.clear();
}

export function wargameName(wargame: string): string {
  const name = known.get(wargame)?.name;
  return name ? `${wargame} ${name}` : wargame;
}

export function wargameLead(wargame: string): string {
  return known.get(wargame)?.lead ?? "";
}

export function wargameAbout(wargame: string): string {
  return known.get(wargame)?.about ?? "";
}

export function rememberWargames(listed: ReadonlyArray<Listed> | undefined): void {
  if (!Array.isArray(listed)) return;
  for (const one of listed) {
    if (!one?.id) continue;
    const kept = { ...known.get(one.id) };
    for (const key of ["name", "lead", "about", "host"] as const) if (typeof one[key] === "string" && (one[key] || key !== "host")) kept[key] = one[key];
    if (typeof one.customers === "boolean") kept.customers = one.customers;
    known.set(one.id, { ...kept, id: one.id });
  }
}

export function wargameHasCustomers(wargame: string): boolean {
  return known.get(wargame)?.customers === true;
}

export function wargameHost(wargame: string): string {
  return known.get(wargame)?.host ?? "";
}

export function useWargames(signedIn: boolean): void {
  const listed = useResource("/api/wargames/", signedIn ? {} : null);
  rememberWargames(listed.data);
}

export function useWargameHost(wargame: string | undefined): string {
  const listed = useResource("/api/wargames/", wargame ? {} : null);
  rememberWargames(listed.data);
  return wargame ? wargameHost(wargame) : "";
}
