import type { Schemas } from "../../api/client";
import { t, tFor, type StringKey } from "../../strings";
import type { MissionStep } from "./MissionsEditor";
import type { WargameTab } from "./wargamePlace";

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
  docker?: string;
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

export function wargameDraftOf(stored: Pick<StoredWargame, "name" | "lead" | "about" | "document">): WargameDraft {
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

function judgeFilesOf(objectives: Objective[]): string[] {
  const used = new Set(objectives.map((objective) => JUDGE_FILE[objective.judge]).filter(Boolean));
  return JUDGE_FILES.filter((file) => used.has(file));
}

export function builtWargame(draft: WargameDraft, stored?: StoredWargame["document"]): WargameBody {
  const document: WargameDocument = { ...draft.document, judge_files: judgeFilesOf(draft.document.objectives) };
  for (const [key, blank] of Object.entries(blankWargame().document)) {
    if (stored && !(key in stored) && JSON.stringify(document[key]) === JSON.stringify(blank)) delete document[key];
  }
  return { wargame: { name: draft.wargame.name, lead: draft.wargame.lead, about: draft.wargame.about }, document };
}

export interface QuickFields {
  name: string;
  docker: string;
}

export const NO_QUICK_FIELDS: QuickFields = { name: "", docker: "" };

export function draftFromQuick(typed: QuickFields): WargameDraft {
  if (!typed.docker.trim()) return { ...blankWargame(), wargame: { ...blankWargame().wargame, name: typed.name } };
  const { wargame, document } = quickWargame({ name: typed.name, docker: dockerImageOf(typed.docker) });
  return wargameDraftOf({ ...wargame, document });
}

export function sameQuickFields(one: QuickFields, other: QuickFields): boolean {
  return one.name === other.name && one.docker === other.docker;
}

export function quickFieldsOf(stored: StoredWargame | undefined): QuickFields {
  return { name: stored?.name ?? "", docker: String(stored?.document?.docker ?? "") };
}

export function quickWargame({ name, docker }: QuickFields, stored?: StoredWargame): WargameBody {
  if (stored) return { wargame: { name, lead: stored.lead, about: stored.about }, document: { ...stored.document, docker } };
  return {
    wargame: { name, lead: t("staff.quick.lead"), about: t("staff.quick.about") },
    document: { docker, judge_files: ["reset"], objectives: [{ key: "flag", name: t("staff.quick.objective"), judge: "values_any", min_matched: 1 }] },
  };
}

const DOCKER_PULL = /^(?:sudo\s+)?docker\s+pull\s+(?:-\S+\s+)*/;
const DOCKER_HUB = "hub.docker.com/";

export function dockerImageOf(pasted: string): string {
  const named = pasted.trim().replace(DOCKER_PULL, "");
  const [kind, owner, image] = (named.split(DOCKER_HUB)[1] ?? "").split(/[?#]/)[0]!.split("/");
  if (kind === "_" && owner) return owner;
  if (kind === "r" && owner && image) return `${owner}/${image}`;
  return named.startsWith("docker ") ? named : named.replace(/\s+/g, "");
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

const FIRST_PARAMETER = { values_any: { min_matched: 1 }, values_account: { account: "" }, values_all: { coverage: 1 }, check: { check: "" } } as const;

export function judgedAs({ key, name }: Pick<Objective, "key" | "name">, judge: Judge): Objective {
  return { key, name, judge, ...FIRST_PARAMETER[judge] };
}

export function blankObjective(objectives: Objective[]): Objective {
  return judgedAs({ key: freshName(objectives.map((one) => one.key), "objective"), name: "" }, "values_any");
}

export function percentOf(share: number): number {
  return Math.round(share * 10_000) / 100;
}

export function shareOf(percent: number): number {
  return Math.round(percent * 100) / 10_000;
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

const WARGAME_FIELDS: Array<[string, StringKey, WargameTab | null]> = [
  ["wargame.name", "staff.wargame.name", null],
  ["wargame.lead", "staff.wargame.tech", "site"],
  ["wargame.about", "staff.wargame.about", null],
  ["document.image", "staff.wargame.image", "site"],
  ["document.docker", "staff.quick.docker", null],
  ["document.port", "staff.wargame.port", "site"],
  ["document.ids_rules", "staff.wargame.ids_rules", "ids"],
  ["document.judge_files", "staff.wargame.objectives", "objectives"],
  ["document.objectives", "staff.wargame.objectives", "objectives"],
  ["document.benign_requests", "staff.wargame.benign", "requests"],
  ["document.attack_requests", "staff.wargame.attack", "requests"],
  ["document.missions", "staff.wargame.missions", "missions"],
];

function wargameField(path: string) {
  return WARGAME_FIELDS.find(([prefix]) => path === prefix || path.startsWith(`${prefix}.`) || path.startsWith(`${prefix}[`));
}

export function wargameFieldTab(path: string): WargameTab | null | undefined {
  return wargameField(path)?.[2];
}

export function wargameFieldName(path: string): string {
  const found = wargameField(path);
  if (!found) return path ? `${t("staff.field.wargame")} / ${path}` : path;
  const [prefix, key] = found;
  const index = /^\[(\d+)\]/.exec(path.slice(prefix.length));
  return index ? t("staff.field.nth", { field: t(key), n: Number(index[1]) + 1 }) : t(key);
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

export function objectiveLabel(document: WargameDocument, key: string): string {
  return document.objectives.find((one) => one.key === key)?.name || key;
}

function textsOf(value: unknown): string[] {
  return Array.isArray(value) ? value.map(String) : [];
}

export const CHECK_GROUPS = ["site", "prepare", "benign_answered", "attack_alerted", "objective_lost"] as const;
export type CheckGroup = (typeof CHECK_GROUPS)[number];

export function checkGroupOf(line: CheckLine): CheckGroup {
  if (line.code === "site_baked" || line.code === "pages_collected") return "site";
  return line.code === "benign_answered" || line.code === "attack_alerted" || line.code === "objective_lost" ? line.code : "prepare";
}

export interface CheckAlert {
  engine: string;
  rule: string;
  signature: string;
  count: number;
}

export function checkAlertsOf(params: Record<string, unknown>): CheckAlert[] {
  const listed = Array.isArray(params.alerts) ? (params.alerts as Array<Record<string, unknown>>) : [];
  return listed.map((one) => ({ engine: String(one.engine ?? ""), rule: String(one.rule ?? ""), signature: String(one.signature ?? ""), count: Number(one.count ?? 1) }));
}

export function alertName(alert: CheckAlert): string {
  const named = `${tFor("engine", alert.engine)} ${alert.rule}`;
  return alert.count > 1 ? `${named} ${t("staff.wargame.try.count", { count: alert.count })}` : named;
}

function paramsOf(line: CheckLine): Record<string, unknown> {
  return (line.params ?? {}) as Record<string, unknown>;
}

export function checkLineName(line: CheckLine, document: WargameDocument): string {
  const params = paramsOf(line);
  switch (checkGroupOf(line)) {
    case "benign_answered":
    case "attack_alerted":
      return requestLabel(document, line.subject);
    case "objective_lost":
      return objectiveLabel(document, line.subject);
    default:
      return line.code === "judge_file"
        ? t("staff.wargame.check_line.judge_file", { file: line.subject, owner: String(params.expected_owner ?? "root"), mode: String(params.expected_mode ?? "700") })
        : tFor("staff.wargame.check_line", line.code);
  }
}

export interface CheckFinding {
  text: string;
  alerts: CheckAlert[];
  signatures: boolean;
}

function benignFinding(line: CheckLine): CheckFinding {
  const params = paramsOf(line);
  const alerts = checkAlertsOf(params);
  if (line.passed) return { text: "", alerts, signatures: false };
  const parts = [t("staff.wargame.check_note.status", { status: String(params.status ?? "") })];
  if (params.expected_status !== undefined) parts.push(t("staff.wargame.check_note.expected_status", { status: String(params.expected_status) }));
  if (params.missing !== undefined) parts.push(t("staff.wargame.check_note.missing", { text: String(params.missing) }));
  return { text: parts.join(", "), alerts, signatures: true };
}

export function checkStateWord(state: string): string {
  return state === "unchecked" ? "" : tFor("staff.wargame.check_state", state);
}

export function namesExpected(signature: string, expect: string): boolean {
  return signature.toLowerCase().includes(expect.toLowerCase());
}

function attackFinding(line: CheckLine): CheckFinding {
  const params = paramsOf(line);
  const expect = typeof params.expect === "string" ? params.expect : "";
  const alerts = checkAlertsOf(params);
  if (line.passed) return { text: "", alerts: expect ? alerts.filter((alert) => namesExpected(alert.signature, expect)) : alerts, signatures: false };
  if (!alerts.length) return { text: t("staff.wargame.check_note.no_alert"), alerts, signatures: true };
  const named = expect && !alerts.some((alert) => namesExpected(alert.signature, expect));
  return { text: named ? t("staff.wargame.check_note.expect_missing", { expect }) : t("staff.wargame.check_note.benign_too"), alerts, signatures: true };
}

function seconds(params: Record<string, unknown>, passed: boolean): string {
  const offset = Number(params.seconds ?? 0);
  return passed && Math.abs(offset) < 0.05 ? "" : t("staff.wargame.check_note.seconds", { seconds: String(params.seconds ?? "") });
}

export function checkFinding(line: CheckLine, document: WargameDocument): CheckFinding {
  const params = paramsOf(line);
  const plain = (text: string): CheckFinding => ({ text, alerts: [], signatures: false });
  switch (line.note) {
    case "answered":
      return benignFinding(line);
    case "alerted":
      return attackFinding(line);
    case "at_line":
      return plain(t("error.at_line", { line: String(params.line ?? ""), message: line.detail }));
    case "seconds":
      return plain(seconds(params, line.passed));
    case "values": {
      const accounts = textsOf(params.accounts);
      const count = Number(params.count ?? 0);
      return plain(accounts.length ? t("staff.wargame.check_note.values_accounts", { count, accounts: accounts.join(", ") }) : t("staff.wargame.check_note.values", { count }));
    }
    case "lost_before":
      return plain(t("staff.wargame.check_note.lost_before", { objectives: textsOf(params.objectives).map((key) => objectiveLabel(document, key)).join(", ") }));
    case "owner_mode":
      return plain(line.passed ? "" : t("staff.wargame.check_note.owner_mode", { owner: String(params.owner ?? ""), mode: String(params.mode ?? "") }));
    case "bake_step":
      return plain(tFor("staff.wargame.check_note.bake_step", String(params.step ?? "")));
    case "pages":
      return plain(t("staff.wargame.check_note.pages", { count: Number(params.count ?? 0) }));
    case "ssh_exit":
      return plain(t("staff.wargame.check_note.ssh_exit", { code: String(params.exit_code ?? "") }));
    case "no_range":
    case "not_taken":
    case "not_aimed":
    case "check_not_printed":
      return plain(tFor("staff.wargame.check_note", line.note));
    default:
      return plain("");
  }
}

export function quickFailure(lines: CheckLine[]): string {
  const failed = lines.find((line) => !line.passed);
  const why = failed?.note === "bake_step" ? String(paramsOf(failed).step) : failed?.note === "no_range" || failed?.note === "pages" ? failed.note : failed?.code;
  return tFor("staff.quick.failed", why ?? "", undefined, "staff.quick.failed.other");
}
