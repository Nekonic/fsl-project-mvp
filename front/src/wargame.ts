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

interface NamesItsWargame {
  wargame?: string | null;
  wargame_name?: string | null;
  wargame_shown?: Omit<Listed, "id"> | null;
}

export function rememberWargamesOf(lines: ReadonlyArray<NamesItsWargame> | undefined): void {
  rememberWargames((lines ?? []).flatMap((line) => (line.wargame
    ? [{ ...line.wargame_shown, id: line.wargame, name: line.wargame_shown?.name ?? line.wargame_name ?? undefined }] : [])));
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
