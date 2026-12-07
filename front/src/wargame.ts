import { useResource } from "./api/hooks";
import { hasString, t } from "./strings";

const hosts = new Map<string, string>();

function shown(key: string): string {
  return hasString(key) ? t(key) : "";
}

export function wargameName(wargame: string): string {
  const name = shown(`wargame.${wargame}`);
  return name ? `${wargame} ${name}` : wargame;
}

export function wargameLead(wargame: string): string {
  return shown(`wargame.${wargame}.lead`);
}

export function wargameAbout(wargame: string): string {
  return shown(`wargame.${wargame}.about`);
}

export function rememberWargames(listed: ReadonlyArray<{ id: string; host: string }> | undefined): void {
  if (!Array.isArray(listed)) return;
  for (const one of listed) if (one?.id && one.host) hosts.set(one.id, one.host);
}

export function wargameHost(wargame: string): string {
  return hosts.get(wargame) ?? "";
}

export function useWargameHost(wargame: string | undefined): string {
  const listed = useResource("/api/wargames/", wargame ? {} : null);
  rememberWargames(listed.data);
  return wargame ? wargameHost(wargame) : "";
}
