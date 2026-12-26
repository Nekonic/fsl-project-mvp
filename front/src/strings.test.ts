import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import table from "@strings/console.json";
import { errorLine, errorText, hasString, REFERENCE, t } from "./strings";
import { sourceFiles } from "./testing/sources";

const SCHEMA = readFileSync("../openapi/schema.yaml", "utf-8");
const FRONT_ONLY_ERRORS = [
  "not_a_problem_file", "not_a_problem_document", "not_a_wargame_file", "not_a_wargame_document", "range_build_failed",
  "timeout", "network", "unknown", "choices", "at_line", "at_file_line",
];

const CODE = sourceFiles().map((path) => readFileSync(path, "utf-8")).join("\n");
const KEYS = Object.keys(table);

function named(pattern: RegExp, text = CODE): string[] {
  return [...text.matchAll(pattern)].map((match) => match[1] as string);
}

function codesOf(name: string): string[] {
  const listed = new RegExp(`\\n {4}${name}:\\n(?: {6}type: string\\n)?(?: {6}enum:\\n)((?: {6}- \\S+\\n)+)`).exec(SCHEMA)?.[1];
  if (!listed) throw new Error(`openapi/schema.yaml has no ${name}`);
  return named(/- ["']?([\w.-]+)["']?\n/g, listed);
}

describe("the console's Korean", () => {
  it("has every key the code names by itself, by its prefix or as a label", () => {
    const prefixes = named(/\btFor\(\s*["'`]([^"'`$]+)["'`]/g);
    const keys = [...named(/\bt\(\s*["'`]([^"'`$]+)["'`]/g), ...named(/\blabel: ["']([a-z_]+\.[\w.-]+)["']/g)];
    expect([keys.length > 300, prefixes.length > 20]).toEqual([true, true]);
    expect(keys.filter((key) => !hasString(key))).toEqual([]);
    expect(prefixes.filter((prefix) => !KEYS.some((key) => key.startsWith(`${prefix}.`)))).toEqual([]);
  });

  it("has no key the code never reads", () => {
    const literals = new Set([...named(/["'`]([\w.-]+)["'`]/g), ...Object.values(table).flatMap((value) => named(REFERENCE, value))]);
    const prefixes = [...named(/\btFor\(\s*["'`]([^"'`$]+)["'`]/g).map((prefix) => `${prefix}.`), ...named(/["']([\w.-]+\.)["']\s*\+/g)];
    const templates = named(/`([\w.-]*(?:\$\{[^`{}]*(?:\{[^`{}]*\}[^`{}]*)*\}[\w.-]*)+)`/g)
      .map((template) => template.split(/\$\{[^`{}]*(?:\{[^`{}]*\}[^`{}]*)*\}/))
      .filter((parts) => parts.some((part) => /[a-z_]\.|\.[a-z_]/.test(part)))
      .map((parts) => new RegExp(`^${parts.map((part) => part.replace(/\./g, "\\.")).join("[\\w.-]+")}$`));
    expect(KEYS.filter((key) => !literals.has(key) && !prefixes.some((prefix) => key.startsWith(prefix)) && !templates.some((template) => template.test(key)))).toEqual([]);
  });

  it.each([
    ["error", "ErrorCodeEnum"], ["end_reason", "EndedReasonEnum"], ["ended_by", "EndedByRoleEnum"], ["phase", "RoundPhaseEnum"], ["matchup", "MatchupEnum"], ["side", "PlayerSideEnum"],
    ["bot_run", "BotRunStatusEnum"], ["mistakes", "MistakeKindEnum"], ["engine", "EngineEnum"], ["users.block", "BlockKindEnum"], ["server_state", "ServerStateEnum"], ["staff.wargame.check_state", "WargameCheckStateEnum"],
  ])("has words under %s for every code of the API's %s", (prefix, name) => {
    expect(codesOf(name).filter((code) => !hasString(`${prefix}.${code}`))).toEqual([]);
  });

  it("explains no error that neither the API nor the front gives", () => {
    const given = [...codesOf("ErrorCodeEnum"), ...FRONT_ONLY_ERRORS];
    expect(KEYS.filter((key) => key.startsWith("error.") && !given.includes(key.slice("error.".length)))).toEqual([]);
    expect(FRONT_ONLY_ERRORS.filter((code) => !CODE.includes(`"${code}"`) && !CODE.includes(`"error.${code}"`))).toEqual([]);
  });

  function namesOf(values: string): string[] {
    let left = values.slice(1, -1);
    for (let before = ""; before !== left;) {
      before = left;
      left = left.replace(/"[^"]*"|`[^`]*`|\([^()]*\)|\[[^[\]]*\]|\{[^{}]*\}/g, "");
    }
    return named(/(?:^|,)\s*(\w+)\s*(?=[:,]|$)/g, left);
  }

  it("is given every value a line has room for, and has room for every value it is given", () => {
    const calls = [...CODE.matchAll(/\bt\(\s*["'`]([^"'`$]+)["'`](?:,\s*(\{(?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})*\}))?\s*\)/g)];
    expect(calls.filter(([, , values]) => values).length).toBeGreaterThan(50);
    const missing = calls.flatMap(([, key, values = ""]) =>
      named(/\{(\w+)\}/g, (table as Record<string, string>)[key!]).filter((name) => !new RegExp(`\\b${name}\\b`).test(values)).map((name) => `${key} {${name}}`));
    expect(missing).toEqual([]);
    const lost = calls.flatMap(([, key, values]) => (values ? namesOf(values) : []).filter((name) => !t(key as keyof typeof table).includes(`{${name}}`)).map((name) => `${key} {${name}}`));
    expect(lost).toEqual([]);
  });

  it("resolves every {@key} a value refers to", () => {
    expect(KEYS.filter((key) => t(key as keyof typeof table).includes("{@"))).toEqual([]);
  });
});

describe("a refusal of the API", () => {
  it.each([
    ["its line", { code: "suricata_syntax", line: 16 }, "16"],
    ["the file its line is in", { path: "/etc/nginx/defence/http.conf", code: "crs_refused", line: 2 }, "http.conf 2번째 줄: "],
    ["its numbers", { code: "password_too_short", params: { min_length: 8 } }, "8"],
    ["the most it may be", { code: "max_length", params: { max: 200 } }, "200"],
    ["the values allowed", { code: "unknown_wargame", params: { choices: ["w1", "w2"] } }, "w1, w2"],
    ["the time a sign-in block ends, in Seoul", { code: "sign_in_blocked", params: { until: "2026-11-28T06:49:00.123456+00:00", retry_after: 600 } }, "15:49"],
    ["the screen's word with the particle it takes", { code: "text_screen_word", params: { word: "정상 사용자", screen: "정상 트래픽" } }, "정상 트래픽으로"],
  ])("is told with %s", (_what, error, said) => {
    expect(errorLine({ path: "", ...error })).toContain(said);
  });

  it("of a mission step names no word of the API, and one of an account name says what it may hold", () => {
    expect(errorLine({ path: "missions[0].check", code: "not_a_check", params: { choices: ["request", "command", "loot"] } })).toBe(t("error.not_a_check"));
    expect(errorLine({ path: "username", code: "invalid", params: {} })).toBe(t("auth.username_rule"));
    expect(errorLine({ path: "email", code: "invalid", params: {} })).toBe(t("error.invalid"));
  });

  it("with a code the front does not know is told as an unknown error", () => {
    expect(errorText({ errors: [{ path: "", code: "no_such_code" }] })).toBe(t("error.unknown"));
  });
});
