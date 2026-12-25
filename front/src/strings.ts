import table from "@strings/console.json";
import { clock, count, ro } from "./format";

export type StringKey = keyof typeof table;
export type StringParams = Record<string, string | number | null | undefined>;

const strings: Record<string, string> = table;

export function hasString(key: string): key is StringKey {
  return Object.prototype.hasOwnProperty.call(strings, key);
}

const COUNTED_PARAMS = new Set([
  "alerts", "allowed", "blank", "blocked", "count", "floor", "left", "matched", "minutes", "more", "others", "rate", "requests", "runs", "seconds",
]);

function filled(text: string, params?: StringParams): string {
  if (!params) return text;
  return text.replace(/\{(\w+)\}/g, (whole, name: string) => {
    const value = params[name];
    if (value === undefined || value === null) return whole;
    return typeof value === "number" && COUNTED_PARAMS.has(name) ? count(value) : String(value);
  });
}

export const REFERENCE = /\{@([\w.-]+)\}/g;

function resolved(key: string, through: string[] = []): string {
  const text = strings[key] ?? key;
  const seen = [...through, key];
  return text.replace(REFERENCE, (whole, named: string) => (hasString(named) && !seen.includes(named) ? resolved(named, seen) : whole));
}

export function t(key: StringKey, params?: StringParams): string {
  return filled(resolved(key), params);
}

export function tFor(prefix: string, code: string, params?: StringParams, fallback?: StringKey): string {
  const key = `${prefix}.${code}`;
  if (hasString(key)) return t(key, params);
  return fallback ? t(fallback, params) : code;
}

export interface ShownError {
  path: string;
  code: string;
  line?: number;
  params?: Record<string, unknown>;
}

export interface ErrorShape {
  errors: ShownError[];
}

const TIME_PARAMS = new Set(["until"]);

function shownParam(name: string, value: unknown): string | null | undefined {
  if (value === null || value === undefined) return value;
  if (TIME_PARAMS.has(name) && typeof value === "string") return clock(value);
  return String(value);
}

function asParams(params: Record<string, unknown> | undefined): StringParams | undefined {
  if (!params) return undefined;
  const shown = Object.fromEntries(Object.entries(params).map(([name, value]) => [name, shownParam(name, value)])) as StringParams;
  const screen = shown.screen;
  return typeof screen === "string" ? { ...shown, screen_ro: ro(screen) } : shown;
}

function choicesOf(error: ShownError): string[] {
  if (error.code === "not_a_check") return [];
  const choices = error.params?.choices;
  return Array.isArray(choices) ? choices.map(String) : [];
}

function refusalWords(error: ShownError): string {
  if (error.code === "invalid" && error.path === "username") return t("auth.username_rule");
  const params = asParams(error.params);
  const limited = params?.max ?? params?.min;
  return limited && hasString(`limit.${error.code}`) ? tFor("limit", error.code, params) : tFor("error", error.code, params, "error.unknown");
}

export function errorLine(error: ShownError): string {
  const choices = choicesOf(error);
  const told = refusalWords(error);
  const said = choices.length ? `${told} ${t("error.choices", { choices: choices.join(", ") })}` : told;
  if (!error.line) return said;
  if (!error.path.startsWith("/")) return t("error.at_line", { line: error.line, message: said });
  return t("error.at_file_line", { file: error.path.slice(error.path.lastIndexOf("/") + 1), line: error.line, message: said });
}

function toolWords(error: ShownError): string {
  const message = error.params?.message;
  return typeof message === "string" ? message.trim() : "";
}

export interface ToldError {
  text: string;
  tool: string;
}

export function errorsTold(shape: ErrorShape | null | undefined): ToldError[] {
  return (shape?.errors ?? []).map((error) => ({ text: errorLine(error), tool: toolWords(error) }));
}

export function errorLines(shape: ErrorShape | null | undefined): string[] {
  return (shape?.errors ?? []).map(errorLine);
}

export function errorText(shape: ErrorShape | null | undefined): string {
  const lines = errorLines(shape);
  return lines.length ? lines.join(" ") : t("error.unknown");
}

export function fieldErrors(shape: ErrorShape | null | undefined): Record<string, string> {
  const byPath: Record<string, string> = {};
  for (const error of shape?.errors ?? []) {
    const path = error.path || "";
    byPath[path] = byPath[path] ? `${byPath[path]} ${errorLine(error)}` : errorLine(error);
  }
  return byPath;
}

export function formErrors(shape: ErrorShape | null | undefined, fields: string[]): string[] {
  return (shape?.errors ?? []).filter((error) => !fields.includes(error.path)).map(errorLine);
}
