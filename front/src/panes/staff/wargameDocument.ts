import type { Schemas } from "../../api/client";
import { t, tFor, type ShownError, type StringKey } from "../../strings";
import type { MissionStep } from "./MissionsEditor";

export type StoredWargame = Schemas["StoredWargame"];
export type WargameLine = Schemas["StaffWargameLine"];
export type WargameBody = Schemas["WargameExportRequest"];
export type CheckLine = Schemas["CheckLine"];
export type TriedAlert = Schemas["TriedAlert"];
export type TryAnswer = Schemas["TryAnswer"];
export type TryRange = Schemas["TryRange"];
export type TriedKind = Schemas["TriedKindEnum"];

export const SITE_PORTS = [80, 443, 3000, 5000, 8000, 8080, 8443] as const;
export const DEFAULT_PORT = 80;
export const JUDGES = ["values_any", "values_account", "values_all", "check"] as const;
export type Judge = (typeof JUDGES)[number];
export const JUDGE_PARAMETER: Record<Judge, "min_matched" | "account" | "coverage" | "check"> = {
  values_any: "min_matched",
  values_account: "account",
  values_all: "coverage",
  check: "check",
};
const JUDGE_FILE: Record<Judge, "reset" | "check"> = { values_any: "reset", values_account: "reset", values_all: "reset", check: "check" };
const JUDGE_FILES = ["reset", "check"] as const;

export interface Objective {
  key: string;
  name: string;
  judge: Judge;
  min_matched?: number;
  account?: string;
  coverage?: number;
  check?: string;
}

export interface HttpRequest {
  method?: string;
  path: string;
  params?: Record<string, string>;
  data?: Record<string, string>;
  json?: unknown;
  headers?: Record<string, string>;
  prefetch?: { from: string; pattern: string };
}

export interface RequestEntry {
  name: string;
  title?: string;
  correlation?: string;
  timeout?: number;
  request?: HttpRequest;
  expected_status?: number;
  expected_text?: string;
  expect?: string;
  tool?: string;
  args?: string[];
  objectives?: string[];
}

export interface WargameDocument {
  image: string;
  port: number;
  judge_files: string[];
  ids_rules: string;
  objectives: Objective[];
  benign_requests: RequestEntry[];
  attack_requests: RequestEntry[];
  missions: MissionStep[];
  [extra: string]: unknown;
}

export interface WargameDraft {
  wargame: { name: string; lead: string; about: string };
  document: WargameDocument;
}

export function blankWargame(): WargameDraft {
  return {
    wargame: { name: "", lead: "", about: "" },
    document: { image: "", port: DEFAULT_PORT, judge_files: [], ids_rules: "", objectives: [], benign_requests: [], attack_requests: [], missions: [] },
  };
}

export function wargameDraftOf(stored: StoredWargame): WargameDraft {
  const document = (stored.document ?? {}) as Partial<WargameDocument>;
  return {
    wargame: { name: stored.name, lead: stored.lead, about: stored.about },
    document: {
      ...document,
      image: document.image ?? "",
      port: document.port ?? DEFAULT_PORT,
      judge_files: document.judge_files ?? [],
      ids_rules: document.ids_rules ?? "",
      objectives: document.objectives ?? [],
      benign_requests: document.benign_requests ?? [],
      attack_requests: document.attack_requests ?? [],
      missions: document.missions ?? [],
    },
  };
}

export function judgeFilesOf(objectives: Objective[]): string[] {
  const used = new Set(objectives.map((objective) => JUDGE_FILE[objective.judge]).filter(Boolean));
  return JUDGE_FILES.filter((file) => used.has(file));
}

export function builtWargame(draft: WargameDraft): WargameBody {
  return {
    wargame: { name: draft.wargame.name, lead: draft.wargame.lead, about: draft.wargame.about },
    document: { ...draft.document, judge_files: judgeFilesOf(draft.document.objectives) },
  };
}

export function freshName(taken: string[], prefix: string): string {
  const held = new Set(taken);
  let number = taken.length + 1;
  while (held.has(`${prefix}-${number}`)) number += 1;
  return `${prefix}-${number}`;
}

export function entryNames(document: WargameDocument): string[] {
  return [...document.benign_requests, ...document.attack_requests].map((entry) => entry.name);
}

export function blankObjective(objectives: Objective[]): Objective {
  return { key: freshName(objectives.map((one) => one.key), "objective"), name: "", judge: "values_any" };
}

export function judgedAs(objective: Objective, judge: Judge): Objective {
  const { key, name } = objective;
  return judge === "values_account" ? { key, name, judge, account: "" } : judge === "check" ? { key, name, judge, check: "" } : { key, name, judge };
}

export function blankEntry(document: WargameDocument, kind: TriedKind): RequestEntry {
  const name = freshName(entryNames(document), kind === "attack" ? "attack" : "benign");
  const request: HttpRequest = { method: "GET", path: "/" };
  return kind === "attack" ? { name, title: "", request, objectives: [] } : { name, title: "", request };
}

const ESCAPED: Record<string, string> = { "%": "%25", "&": "%26", "=": "%3D", "\n": "%0A", "\r": "%0D" };
const UNESCAPED: Record<string, string> = Object.fromEntries(Object.entries(ESCAPED).map(([plain, coded]) => [coded, plain]));

function escapedPart(text: string, keepEquals: boolean): string {
  return text.replace(keepEquals ? /[%&\n\r]/g : /[%&=\n\r]/g, (found) => ESCAPED[found] ?? found);
}

function unescapedPart(text: string): string {
  return text.replace(/%(25|26|3D|0A|0D)/gi, (found) => UNESCAPED[found.toUpperCase()] ?? found);
}

function pairsText(pairs: Record<string, string>): string {
  return Object.entries(pairs).map(([name, value]) => `${escapedPart(name, false)}=${escapedPart(String(value), true)}`).join("&");
}

function pairsOf(text: string): Record<string, string> {
  const pairs: Record<string, string> = {};
  for (const part of text.split("&")) {
    if (!part) continue;
    const at = part.indexOf("=");
    const name = unescapedPart(at < 0 ? part : part.slice(0, at));
    pairs[name] = at < 0 ? "" : unescapedPart(part.slice(at + 1));
  }
  return pairs;
}

export function requestText(request: HttpRequest | undefined): string {
  if (!request) return "";
  const query = request.params && Object.keys(request.params).length ? `?${pairsText(request.params)}` : "";
  const lines = [`${request.method ?? "GET"} ${request.path ?? ""}${query}`];
  for (const [name, value] of Object.entries(request.headers ?? {})) lines.push(`${name}: ${value}`);
  const body = request.json !== undefined ? JSON.stringify(request.json, null, 2) : request.data && Object.keys(request.data).length ? pairsText(request.data) : "";
  return body ? `${lines.join("\n")}\n\n${body}` : lines.join("\n");
}

function jsonOf(text: string): { parsed: unknown } | null {
  const kept = text.trim();
  if (!kept.startsWith("{") && !kept.startsWith("[")) return null;
  try {
    return { parsed: JSON.parse(kept) as unknown };
  } catch {
    return null;
  }
}

const HTTP_VERSION = /\s+HTTP\/\d+(\.\d+)?$/i;

export function requestOf(text: string, prefetch?: HttpRequest["prefetch"]): HttpRequest {
  const normalised = text.replace(/\r\n/g, "\n");
  const split = normalised.indexOf("\n\n");
  const head = (split < 0 ? normalised : normalised.slice(0, split)).split("\n");
  const body = split < 0 ? "" : normalised.slice(split + 2);
  const first = (head[0] ?? "").trim();
  const space = first.search(/\s/);
  const method = (space < 0 ? first : first.slice(0, space)) || "GET";
  const target = space < 0 ? "" : first.slice(space + 1).trim().replace(HTTP_VERSION, "");
  const at = target.indexOf("?");
  const request: HttpRequest = { method: method.toUpperCase(), path: at < 0 ? target : target.slice(0, at) };
  const params = at < 0 ? {} : pairsOf(target.slice(at + 1));
  if (Object.keys(params).length) request.params = params;
  const headers: Record<string, string> = {};
  for (const line of head.slice(1)) {
    const colon = line.indexOf(":");
    if (colon > 0) headers[line.slice(0, colon).trim()] = line.slice(colon + 1).trim();
  }
  if (Object.keys(headers).length) request.headers = headers;
  if (body.trim()) {
    const json = jsonOf(body);
    if (json) request.json = json.parsed;
    else request.data = pairsOf(body.trim());
  }
  if (prefetch && (prefetch.from || prefetch.pattern)) request.prefetch = prefetch;
  return request;
}

const PLAIN_ARGUMENT = /^[\w\-.,:/=*{}@+%]+$/;

export function commandText(tool: string | undefined, args: string[] | undefined): string {
  return [tool ?? "", ...(args ?? [])].map((part) => (PLAIN_ARGUMENT.test(part) ? part : `'${part.replace(/'/g, "'\\''")}'`)).join(" ").trim();
}

export function commandOf(text: string): { tool: string; args: string[] } {
  const parts: string[] = [];
  let current = "";
  let started = false;
  let quote: "'" | "\"" | null = null;
  for (let index = 0; index < text.length; index += 1) {
    const char = text[index] as string;
    if (quote) {
      if (char === quote) quote = null;
      else if (char === "\\" && quote === "\"" && index + 1 < text.length) current += text[++index];
      else current += char;
    } else if (char === "'" || char === "\"") {
      quote = char;
      started = true;
    } else if (char === "\\" && index + 1 < text.length) {
      current += text[++index];
      started = true;
    } else if (/\s/.test(char)) {
      if (started) parts.push(current);
      current = "";
      started = false;
    } else {
      current += char;
      started = true;
    }
  }
  if (started) parts.push(current);
  const [tool = "", ...args] = parts;
  return { tool, args };
}

export function triedEntry(entry: RequestEntry): Record<string, unknown> {
  const { name: _name, objectives: _objectives, expect, ...rest } = entry;
  return expect ? { ...rest, expect } : rest;
}

export function wargameNumber(id: string): number {
  const found = /^w(\d+)$/.exec(id);
  return found ? Number(found[1]) : 0;
}

export function nextWargameId(listed: Array<{ id: string }>): string {
  const taken = new Set(listed.map((one) => wargameNumber(one.id)).filter(Boolean));
  let number = 1;
  while (taken.has(number)) number += 1;
  return `w${number}`;
}

export function siteDomain(listed: Array<{ id: string; site?: string }>): string {
  const named = listed.find((one) => one.site && one.site.startsWith(`${one.id}.`));
  return named?.site ? named.site.slice(named.id.length + 1) : "";
}

const WARGAME_FIELDS: Array<[string, StringKey]> = [
  ["wargame.name", "staff.wargame.name"],
  ["wargame.lead", "staff.wargame.tech"],
  ["wargame.about", "staff.wargame.about"],
  ["document.image", "staff.wargame.image"],
  ["document.port", "staff.wargame.port"],
  ["document.ids_rules", "staff.wargame.ids_rules"],
  ["document.judge_files", "staff.wargame.objectives"],
  ["document.objectives", "staff.wargame.objectives"],
  ["document.benign_requests", "staff.wargame.benign"],
  ["document.attack_requests", "staff.wargame.attack"],
  ["document.missions", "staff.wargame.missions"],
];

export function wargameFieldName(path: string): string {
  const found = WARGAME_FIELDS.find(([prefix]) => path === prefix || path.startsWith(`${prefix}.`) || path.startsWith(`${prefix}[`));
  if (!found) return path ? `${t("staff.field.wargame")} · ${path}` : path;
  const [prefix, key] = found;
  const index = /^\[(\d+)\]/.exec(path.slice(prefix.length));
  return index ? t("staff.field.nth", { field: t(key), n: Number(index[1]) + 1 }) : t(key);
}

export function checkLineName(line: CheckLine): string {
  return tFor("staff.wargame.check_line", line.code);
}

export function entrySummary(entry: RequestEntry): string {
  if (entry.tool) return commandText(entry.tool, entry.args);
  const request = entry.request;
  return request ? `${request.method ?? "GET"} ${request.path ?? ""}` : "";
}

export function entryLabel(entry: RequestEntry): string {
  return entry.title || entrySummary(entry);
}

function requestLabel(document: WargameDocument, name: string): string {
  const entry = [...document.benign_requests, ...document.attack_requests].find((one) => one.name === name);
  return entry ? entryLabel(entry) : name;
}

function objectiveLabel(document: WargameDocument, key: string): string {
  return document.objectives.find((one) => one.key === key)?.name || key;
}

export function checkSubject(line: CheckLine, document: WargameDocument): string {
  if (!line.subject) return "";
  return document.objectives.some((one) => one.key === line.subject) ? objectiveLabel(document, line.subject) : requestLabel(document, line.subject);
}

function textsOf(value: unknown): string[] {
  return Array.isArray(value) ? value.map(String) : [];
}

function alertsText(value: unknown): string {
  const alerts = Array.isArray(value) ? (value as Array<{ alert?: unknown; count?: unknown }>) : [];
  return alerts.map((one) => {
    const count = Number(one.count ?? 1);
    return count > 1 ? `${String(one.alert ?? "")} ${t("staff.wargame.try.count", { count })}` : String(one.alert ?? "");
  }).join("; ");
}

function answeredText(params: Record<string, unknown>): string {
  const parts = [t("staff.wargame.check_note.status", { status: String(params.status ?? "") })];
  if (params.expected_status !== undefined) parts.push(t("staff.wargame.check_note.expected_status", { status: String(params.expected_status) }));
  if (params.missing !== undefined) parts.push(t("staff.wargame.check_note.missing", { text: String(params.missing) }));
  const alerts = alertsText(params.alerts);
  if (alerts) parts.push(t("staff.wargame.check_note.alerts", { alerts }));
  return parts.join(", ");
}

function alertedText(params: Record<string, unknown>): string {
  const alerts = alertsText(params.alerts);
  return [t("staff.wargame.check_note.expect", { expect: String(params.expect ?? "") }),
    alerts ? t("staff.wargame.check_note.alerts", { alerts }) : t("staff.wargame.check_note.no_alert")].join(", ");
}

export function checkDetail(line: CheckLine, document: WargameDocument): string {
  const params = (line.params ?? {}) as Record<string, unknown>;
  switch (line.note) {
    case "":
      return "";
    case "seconds":
      return t("staff.wargame.check_note.seconds", { seconds: String(params.seconds ?? "") });
    case "values": {
      const accounts = textsOf(params.accounts);
      const count = Number(params.count ?? 0);
      return accounts.length ? t("staff.wargame.check_note.values_accounts", { count, accounts: accounts.join(", ") }) : t("staff.wargame.check_note.values", { count });
    }
    case "lost_before":
      return t("staff.wargame.check_note.lost_before", { objectives: textsOf(params.objectives).map((key) => objectiveLabel(document, key)).join(", ") });
    case "answered":
      return answeredText(params);
    case "alerted":
      return alertedText(params);
    case "taken":
      return t("staff.wargame.check_note.taken", { requests: textsOf(params.requests).map((name) => requestLabel(document, name)).join(", ") });
    case "not_taken":
    case "not_aimed":
    case "check_printed":
    case "check_not_printed":
      return tFor("staff.wargame.check_note", line.note);
    default:
      return line.detail;
  }
}

export function errorsOfWargame(errors: ShownError[], prefix: string): ShownError[] {
  return errors.filter((error) => error.path === prefix || error.path.startsWith(`${prefix}.`) || error.path.startsWith(`${prefix}[`));
}
