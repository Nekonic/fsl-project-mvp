import type { Schemas } from "../api/client";
import { useResource, useSession } from "../api/hooks";
import { botExitText, withStoppedEarly } from "../botRun";
import { clockSeconds, count, eul, responseSeconds } from "../format";
import { to } from "../links";
import { JudgeWait, SCORE_EVENTS, ScoreReport, judgeAtOf, useReadAgainWhilePending, useSettledWhenJudged, type JudgeTime } from "../panes/Score";
import type { Side } from "../panes/types";
import { usePlace } from "../router";
import { rangeCrumbs } from "./Result";
import { endedByText, endedReason } from "./roundText";
import type { PageProps } from "../routes";
import { AppPage } from "../shell/AppPage";
import { hasString, t, tFor, type StringParams } from "../strings";
import {
  Badge, Badges, Button, Card, CardHead, ErrorNotice, Hero, KeyValue, Loading, Notice, PageBody, Stack, Table, Task, Text, matchupTileLook, type Column,
} from "../ui";

type DebriefShown = Schemas["Debrief"];
type CardShown = Schemas["CardShown"];
type ScoreShown = Schemas["Score"];

export interface BotLine {
  side: string;
  step: string;
  model: string;
  status: string;
  exit: string;
  cost_usd: number | null;
  turns: number | null;
  refusals: number;
  writing?: boolean;
  left_of_round_s?: number | null;
}

export interface TimelineRow {
  lane: string;
  kind: string;
  at: string | null;
  [field: string]: unknown;
}

interface ObjectiveMark {
  key: string;
  detected: boolean;
  responded: boolean;
  response_seconds?: number | null;
}

const LANES = ["attack", "defence"] as const;
function text(row: TimelineRow, field: string): string {
  const value = row[field];
  return value === null || value === undefined || value === "" ? "" : String(value);
}

function engineOf(row: TimelineRow): string {
  return tFor("engine", text(row, "engine"));
}

function mark(on: boolean): string {
  return t(on ? "mark.yes" : "mark.no");
}

function paramsOf(row: TimelineRow, marks: ObjectiveMark[], pending: boolean, endedBy: string): StringParams {
  const params: StringParams = {};
  for (const [field, value] of Object.entries(row)) {
    if (typeof value === "string" || typeof value === "number") params[field] = value;
  }
  for (const field of ["origin", "case", "ip", "tool", "exit_code", "signature", "command", "name", "version"]) params[field] = text(row, field);
  if (typeof row.case === "string" && typeof row.title === "string" && row.title) params.case = row.title;
  if ("engine" in row) params.engine = engineOf(row);
  if (typeof row.ip === "string" && row.ip) params.eul = eul(row.ip);
  if (row.kind === "rule.tested") params.result = t(row.passed ? "debrief.test.passed" : "debrief.test.failed");
  if (row.kind === "round.ended") params.reason = endedReason(text(row, "reason"), endedBy);
  if (row.kind === "bot_note") {
    params.note = tFor("debrief.note", text(row, "note"));
    params.text = text(row, "text");
  }
  if (typeof row.count === "number") params.count = row.count;
  if (row.kind === "defence.mistake") {
    params.mistake = mistakesOf(row).map((one) => tFor("debrief.mistake", one)).join(t("mistakes.and"));
    params.left = text(row, "left");
  }
  if (typeof row.alerts === "number") params.alerts = row.alerts;
  return params;
}

const CUSTOMER_DENIED = "customer_denied";

function mistakesOf(row: TimelineRow): string[] {
  const named = Array.isArray(row.mistakes) && row.mistakes.length ? row.mistakes.map(String) : [text(row, "mistake")];
  return named.filter(Boolean);
}

export function mistakesOnTheirTest(rows: TimelineRow[]): TimelineRow[] {
  const tested = new Map<string, TimelineRow>();
  for (const row of rows) if (row.kind === "rule.tested") tested.set(`${text(row, "engine")}:${text(row, "test")}`, row);
  const folded = new Map<TimelineRow, TimelineRow>();
  const shown: TimelineRow[] = [];
  for (const row of rows) {
    if (row.kind !== "defence.mistake") {
      shown.push(row);
      continue;
    }
    const test = tested.get(`${text(row, "engine")}:${text(row, "test")}`);
    if (!test) {
      shown.push({ ...row, kind: "rule.tested", passed: false, mistake: row });
      continue;
    }
    folded.set(test, { ...test, passed: false, mistake: row });
  }
  return shown.map((row) => folded.get(row) ?? row);
}

function mistakeParts(row: TimelineRow, params: StringParams): RowParts {
  const main = t("debrief.row.rule.tested", params);
  const mistake = row.mistake;
  if (!mistake || typeof mistake !== "object") return parts(main);
  const made = mistake as TimelineRow;
  const madeCount = numberOf(made, "count") ?? 0;
  const left = numberOf(made, "left") ?? 0;
  return parts(main, {
    sub: mistakesOf(made).includes(CUSTOMER_DENIED) ? [t("debrief.mistake.customer_denied")] : [],
    facts: [
      [t("r51.debrief.fact.mistake"), t("r51.debrief.fact.mistake_times", { count: madeCount })],
      [t("r32.debrief.fact.left"), t("r51.debrief.fact.left_of", { left, allowed: madeCount + left })],
    ],
  });
}

const HTTP_STATUS = /^\d{3}$/;

export function accessRefusal(row: TimelineRow): boolean {
  const rule = typeof row.rule === "string" ? row.rule : "";
  return row.kind === "alerts" && row.engine === "waf" && HTTP_STATUS.test(rule)
    && typeof row.signature === "string" && row.signature.startsWith(`${rule} `);
}

export const GIVEN_UP_BY = "player";

const SUMMARY_KINDS = new Set(["free_actions"]);
const SAME_SECOND_ORDER = ["origin.spent", "origins.spent", "origin.switched"];

function sameSecondRank(row: TimelineRow): number {
  if (SUMMARY_KINDS.has(row.kind)) return SAME_SECOND_ORDER.length + 1;
  const at = SAME_SECOND_ORDER.indexOf(row.kind);
  return at < 0 ? 0 : at + 1;
}

function secondOf(row: TimelineRow): number | null {
  if (!row.at) return null;
  const at = Date.parse(row.at);
  return Number.isNaN(at) ? null : Math.floor(at / 1000);
}

export function underTheirRows(rows: TimelineRow[]): TimelineRow[] {
  const owners = new Set(rows.map((row) => row.id).filter((id): id is string => typeof id === "string" && id !== ""));
  const owned = (row: TimelineRow) => typeof row.for_row === "string" && owners.has(row.for_row);
  const placed: TimelineRow[] = [];
  const ownersSeen = new Set<string>();
  for (const row of rows) {
    if (owned(row)) continue;
    placed.push(row);
    if (typeof row.id !== "string" || !row.id || ownersSeen.has(row.id)) continue;
    ownersSeen.add(row.id);
    placed.push(...rows.filter((one) => owned(one) && one.for_row === row.id).map((one) => ({ ...one, under: true })));
  }
  return placed;
}

export function actionsBeforeSummaries(rows: TimelineRow[]): TimelineRow[] {
  const ordered: TimelineRow[] = [];
  let run: TimelineRow[] = [];
  const flush = () => {
    ordered.push(...run.map((row, index) => ({ row, index }))
      .sort((one, other) => sameSecondRank(one.row) - sameSecondRank(other.row) || one.index - other.index)
      .map((one) => one.row));
    run = [];
  };
  for (const row of rows) {
    const second = secondOf(row);
    if (run[0] && (second === null || second !== secondOf(run[0]))) flush();
    run.push(row);
  }
  flush();
  return ordered;
}

interface MatchedRule {
  rule: string;
  signature: string;
  count: number | null;
}

function countOf(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) && value > 0 ? value : null;
}

function requestGroup(row: TimelineRow): MatchedRule[] | null {
  if (row.kind !== "alerts" || accessRefusal(row)) return null;
  if (!Array.isArray(row.matched) || !row.matched.length || typeof row.requests !== "number" || typeof row.blocked !== "number") return null;
  return row.matched.map((one: { rule?: unknown; signature?: unknown; count?: unknown }) => ({ rule: String(one.rule ?? ""), signature: String(one.signature ?? ""), count: countOf(one.count) }));
}

export function matchedRuleLines(row: TimelineRow): string[] {
  return (requestGroup(row) ?? []).map((one) => (one.count !== null ? countedRuleLine(one, one.count) : ruleLine(one)));
}

function countedRuleLine(one: MatchedRule, times: number): string {
  return one.rule && one.rule !== one.signature
    ? t("r49.debrief.rule_alerts", { rule: one.rule, signature: one.signature, count: count(times) })
    : t("r49.debrief.signature_alerts", { signature: one.signature, count: count(times) });
}

export type Fact = [string, string];

export interface RowParts {
  main: string;
  sub: string[];
  facts: Fact[];
  rules: string[];
  rulesMore: string;
}

function parts(main: string, more: Partial<Omit<RowParts, "main">> = {}): RowParts {
  return { main, sub: more.sub ?? [], facts: more.facts ?? [], rules: more.rules ?? [], rulesMore: more.rulesMore ?? "" };
}

export const SITE_PANE = "site";

export function fromSitePane(row: TimelineRow): boolean {
  return row.via === SITE_PANE;
}

function matchedOf(row: TimelineRow): MatchedRule[] {
  if (!Array.isArray(row.matched)) return [];
  return row.matched.filter((one): one is Record<string, unknown> => Boolean(one) && typeof one === "object")
    .map((one) => ({ rule: String(one.rule ?? ""), signature: String(one.signature ?? ""), count: countOf(one.count) }))
    .filter((one) => one.rule || one.signature);
}

function ruleLine(one: MatchedRule): string {
  return one.rule && one.rule !== one.signature ? t("r23.debrief.row.alerts_rule", { rule: one.rule, signature: one.signature }) : one.signature;
}

export function ownRuleLines(row: TimelineRow): string[] {
  return row.kind === "alerts" ? [] : matchedOf(row).map(ruleLine);
}

function numberOf(row: TimelineRow, field: string): number | null {
  const value = row[field];
  return typeof value === "number" ? value : null;
}

interface OriginCount {
  ip: string;
  count: number;
}

export function originsOf(row: TimelineRow): OriginCount[] {
  if (!Array.isArray(row.origins)) return [];
  return row.origins.filter((one): one is Record<string, unknown> => Boolean(one) && typeof one === "object")
    .map((one) => ({ ip: String(one.ip ?? ""), count: Number(one.count) }))
    .filter((one) => one.ip && Number.isFinite(one.count));
}

export function actionFacts(row: TimelineRow): Fact[] {
  const facts: Fact[] = [];
  const tool = text(row, "tool");
  const origin = text(row, "origin");
  const requests = row.kind === "alerts" ? null : numberOf(row, "requests") ?? (Array.isArray(row.actions) && row.kind !== "free_actions" ? numberOf(row, "count") : null);
  const alerted = row.kind === "alerts" ? null : numberOf(row, "alerted_requests");
  const blocked = numberOf(row, "blocked");
  const denied = numberOf(row, "denied");
  const limited = numberOf(row, "limited");
  if (tool && row.kind !== "tool.started" && row.kind !== "tool.ended") facts.push([t("r32.debrief.fact.tool"), tool]);
  const origins = originsOf(row);
  if (origins.length > 1) facts.push([t("col.origin_ip"), origins.map((one) => t("r46.debrief.origin_requests", { ip: one.ip, count: count(one.count) })).join(", ")]);
  else if (origin) facts.push([t("col.origin_ip"), origin]);
  if (requests !== null) facts.push([t("r32.debrief.fact.requests"), t("r32.debrief.fact.times", { count: requests })]);
  if (alerted !== null) facts.push([t("r52.col.alerted_requests"), t("r32.debrief.fact.times", { count: alerted })]);
  const refusals = blocked !== null && row.engine !== "ids" && (row.kind !== "alerts" || requestGroup(row) || blocked > 0);
  if (refusals) facts.push([t("r32.debrief.fact.blocked"), t("r32.debrief.fact.times", { count: blocked })]);
  if ((refusals && row.kind !== "alerts") || denied) facts.push([t("r40.debrief.fact.denied"), t("r32.debrief.fact.times", { count: denied ?? 0 })]);
  if (limited) facts.push([t("r40.debrief.fact.limited"), t("r32.debrief.fact.times", { count: limited })]);
  return facts;
}

function alertParts(row: TimelineRow, params: StringParams): RowParts {
  const main = t("r32.debrief.alerts", { engine: engineOf(row), count: count(Number(row.count)) });
  if (requestGroup(row)) {
    const others = numberOf(row, "other_rules");
    return parts(t("r52.debrief.alerted_requests", { engine: engineOf(row), count: count(Number(row.requests)) }), {
      facts: actionFacts(row), rules: matchedRuleLines(row), rulesMore: others ? t("r32.debrief.other_rules", { others: count(others) }) : "",
    });
  }
  if (accessRefusal(row)) {
    const key = numberOf(row, "limited") ? "r40.debrief.limited_requests" : "r40.debrief.denied_requests";
    return parts(t(key, { engine: engineOf(row), count: count(Number(row.count)) }), { facts: Array.isArray(row.actions) ? [] : [[t("r32.debrief.fact.status"), text(row, "rule")]] });
  }
  const others = typeof row.rules === "number" && row.rules > 1 ? t("r32.debrief.other_rules", { others: row.rules - 1 }) : "";
  const rule = typeof row.rule === "string" && row.rule ? t("r23.debrief.row.alerts_rule", { rule: row.rule, signature: text(row, "signature") }) : text(row, "signature");
  return parts(main, { rules: [rule].filter(Boolean), rulesMore: others, facts: actionFacts(row) });
}

function ranOf(row: TimelineRow): string {
  if (typeof row.case === "string" && row.case) return typeof row.title === "string" && row.title ? row.title : row.case;
  return t("debrief.row.tool.run_number", { run: text(row, "run") });
}

export function rowParts(row: TimelineRow, marks: ObjectiveMark[] = [], pending = false, endedBy = ""): RowParts {
  const params = paramsOf(row, marks, pending, endedBy);
  if (row.kind === "alerts") return alertParts(row, params);
  if (row.kind === "command.run") return parts(text(row, "command") || text(row, "tool"), { sub: commandRest(row), facts: actionFacts(row), rules: ownRuleLines(row) });
  if (row.kind === "case") return parts(t("debrief.row.case", params), { facts: actionFacts(row), rules: ownRuleLines(row) });
  if (row.kind === "tool.started") return parts(t("debrief.row.tool.started", params), { sub: [ranOf(row)], facts: actionFacts(row), rules: ownRuleLines(row) });
  if (row.kind === "tool.ended") {
    const stopped = typeof row.stopped_by === "string" && row.stopped_by;
    if (stopped) return parts(tFor("debrief.row.tool.stopped_by", String(row.stopped_by), params, "debrief.row.tool.ended"), { sub: [ranOf(row)] });
    return parts(t("debrief.row.tool.ended", params), { sub: [ranOf(row)], facts: [[t("r32.debrief.fact.exit_code"), text(row, "exit_code")]] });
  }
  if (row.kind === "objective.lost" && row.penalty === true) return parts(t("debrief.row.objective.lost_by_penalty", params), { sub: [t("r32.debrief.penalty_rule")] });
  if (row.kind === "round.ended") return parts(t("debrief.row.round.ended"), { sub: [params.reason ? String(params.reason) : ""].filter(Boolean) });
  if (row.kind === "rule.tested" && row.mistake) return mistakeParts(row, params);
  if (fromSitePane(row)) return parts(t("r35.debrief.site_requests", { count: count(siteRequestCount(row)) }), { facts: actionFacts(row).filter(([label]) => label !== t("r32.debrief.fact.requests")), rules: ownRuleLines(row) });
  if (row.kind === "free_actions") return parts(eventText(row, params), { facts: actionFacts(row).filter(([label]) => label !== t("col.origin_ip")), rules: ownRuleLines(row) });
  return parts(eventText(row, params), { rules: ownRuleLines(row) });
}

function commandRest(row: TimelineRow): string[] {
  const rest = numberOf(row, "command_rest");
  return rest ? [t("r46.debrief.more_commands", { count: count(rest) })] : [];
}

function siteRequestCount(row: TimelineRow): number {
  const said = numberOf(row, "requests") ?? numberOf(row, "count");
  if (said !== null) return said;
  return Array.isArray(row.actions) ? row.actions.length : 0;
}

export function rowText(row: TimelineRow, marks: ObjectiveMark[] = [], pending = false, endedBy = ""): string {
  return rowParts(row, marks, pending, endedBy).main;
}

function eventText(row: TimelineRow, params: StringParams): string {
  if (row.kind === "origin.spent" && row.by === GIVEN_UP_BY) return t("debrief.row.origin.given_up", params);
  if (row.kind === "commands.stopped") {
    return typeof row.until === "string" && row.until
      ? t("debrief.row.commands.stopped", { ...params, until: clockSeconds(row.until) })
      : t("debrief.row.commands.stopped_to_end", params);
  }
  if (row.kind === "free_actions" && typeof row.until === "string" && typeof row.at === "string"
    && clockSeconds(row.until) !== clockSeconds(row.at)) {
    return t("debrief.row.free_actions_span", { ...params, until: clockSeconds(row.until) });
  }
  if (row.kind === "loot.refused") return lootRefusedText(row, params);
  if (row.kind === "origin.spent") return tFor("debrief.row.origin.spent_by", text(row, "by"), params, "debrief.row.origin.spent");
  return tFor("debrief.row", row.kind, params, row.kind.startsWith("loot.") ? "debrief.row.loot.submitted" : undefined);
}

function wrongAccounts(row: TimelineRow): string[] {
  return Array.isArray(row.wrong) ? row.wrong.filter((one): one is string => typeof one === "string" && one.trim() !== "") : [];
}

export function lootRefusedText(row: TimelineRow, params: StringParams = {}): string {
  const wrong = wrongAccounts(row);
  if (text(row, "reason") === "no_match" && wrong.length) return t("r28.loot.wrong_rows", { names: wrong.join(", ") });
  return tFor("debrief.row.loot.refused", text(row, "reason"), params, "debrief.row.loot.refused");
}

export interface IntentLine {
  side: string;
  text: string;
}

export function intentsOf(row: TimelineRow): IntentLine[] {
  if (!Array.isArray(row.intents)) return [];
  return (row.intents as IntentLine[]).filter((one) => one && typeof one.text === "string" && one.text.trim() !== "");
}

export interface FreeActionLine {
  key: string;
  text: string;
  nested?: boolean;
  command?: string;
  more?: boolean;
  commandHead?: boolean;
}

export const LISTED_REQUESTS_AT_MOST = 20;

function requestText(named: Record<string, unknown>): string {
  const path = typeof named.path === "string" ? named.path : "";
  const query = typeof named.query === "string" && named.query && !path.includes("?") ? `?${named.query.replace(/^\?/, "")}` : "";
  const status = typeof named.status === "number" || (typeof named.status === "string" && named.status) ? String(named.status) : "";
  return [named.method, `${path}${query}`, status].filter((part) => typeof part === "string" && part).join(" ");
}

function wholeNumber(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 ? Math.floor(value) : null;
}

function listedRequests(named: Record<string, unknown>): number {
  return Array.isArray(named.requests) ? Math.max(1, named.requests.length) : 1;
}

function restOf(named: Record<string, unknown>): number {
  const rest = wholeNumber(named.rest) ?? wholeNumber(named.more);
  if (rest !== null) return rest;
  const total = wholeNumber(named.request_count) ?? wholeNumber(named.requests_total) ?? (Array.isArray(named.requests) ? wholeNumber(named.count) : null);
  return total === null ? 0 : Math.max(0, total - listedRequests(named));
}

function actionLines(one: unknown, key: string): FreeActionLine[] {
  if (typeof one === "string") return one.trim() ? [{ key, text: one.trim() }] : [];
  if (!one || typeof one !== "object") return [];
  const named = one as Record<string, unknown>;
  const command = typeof named.command === "string" && named.command ? named.command : "";
  const request = requestText(named);
  const tool = typeof named.tool === "string" && named.tool ? named.tool : "";
  const nested = Array.isArray(named.requests) ? named.requests.flatMap((inner, index) => actionLines(inner, `${key}.${index}`)) : [];
  const rest = restOf(named);
  const under = [...(request ? [{ key: `${key}.request`, text: request }] : []), ...nested,
    ...(rest > 0 ? [{ key: `${key}.more`, text: t("r33.debrief.more_actions", { count: count(rest) }), more: true }] : [])];
  const head = command || tool;
  if (!head) return under;
  return [{ key, text: head, command: head }, ...under.map((line) => ({ ...line, nested: true }))];
}

function requestCount(one: unknown): number {
  if (!one || typeof one !== "object") return 1;
  const named = one as Record<string, unknown>;
  return listedRequests(named) + restOf(named);
}

export function freeActionLines(row: TimelineRow): FreeActionLine[] {
  if (!Array.isArray(row.actions)) return [];
  const lines: FreeActionLine[] = [];
  let lastCommand: string | undefined;
  row.actions.forEach((one: unknown, index: number) => {
    for (const line of actionLines(one, `${index}`)) {
      if (line.command !== undefined) {
        if (line.command === lastCommand) continue;
        lastCommand = line.command;
        lines.push({ key: line.key, text: line.text, commandHead: true });
      } else {
        if (!line.nested) lastCommand = undefined;
        lines.push(line);
      }
    }
  });
  const listed = row.actions.reduce((sum: number, one: unknown) => sum + requestCount(one), 0);
  const rest = wholeNumber(row.rest);
  const total = rest !== null ? listed + rest : typeof row.count === "number" ? row.count : listed;
  if (lines.filter(isRequestLine).length > LISTED_REQUESTS_AT_MOST) return capRequestLines(lines, total);
  return total > listed ? [...lines, { key: "more", text: t("r33.debrief.more_actions", { count: count(total - listed) }), more: true }] : lines;
}

function isRequestLine(line: FreeActionLine): boolean {
  return !line.more && !line.commandHead;
}

function capRequestLines(lines: FreeActionLine[], total: number): FreeActionLine[] {
  const kept: FreeActionLine[] = [];
  let shown = 0;
  for (const line of lines) {
    if (line.more) continue;
    if (shown >= LISTED_REQUESTS_AT_MOST) break;
    if (isRequestLine(line)) shown += 1;
    kept.push(line);
  }
  return [...kept, { key: "more", text: t("r33.debrief.more_actions", { count: count(Math.max(0, total - shown)) }), more: true }];
}

export function respondedText(objective: ObjectiveMark): string {
  const seconds = objective.response_seconds;
  if (objective.responded && typeof seconds === "number") return t("r31.objective.responded_in", { mark: mark(true), seconds: Math.max(1, Math.ceil(seconds)) });
  return t("r24.objective.responded", { mark: mark(objective.responded) });
}

function ObjectiveMarks({ mark: objective, pending }: { mark: ObjectiveMark | undefined; pending: boolean }) {
  if (!objective || pending) return null;
  return (
    <Badges>
      <Badge tone={objective.detected ? "info" : "neutral"}>{t("r24.objective.detected", { mark: mark(objective.detected) })}</Badge>
      <Badge tone={objective.responded ? "info" : "neutral"}>{respondedText(objective)}</Badge>
    </Badges>
  );
}

function BotNote({ label, said }: { label: string; said: string }) {
  return (
    <div class="bot-note">
      <Text strong>{label}</Text>
      <Text>{said}</Text>
    </div>
  );
}

function ActionLine({ line }: { line: FreeActionLine }) {
  if (line.more) return <Text small>{line.text}</Text>;
  if (line.commandHead) return <Text mono small clamp title={line.text}>{line.text}</Text>;
  return <Text mono small cut title={line.text}>{line.text}</Text>;
}

function laneCell(row: TimelineRow, lane: string, marks: ObjectiveMark[], pending: boolean, endedBy: string, rows: TimelineRow[]) {
  if (row.lane !== lane && row.lane !== "both" && row.kind !== "round.ended") return null;
  const said = rowParts(row, marks, pending, endedBy);
  const intents = intentsOf(row);
  const actions = freeActionLines(row);
  const objective = row.kind === "objective.lost" && row.penalty !== true ? marks.find((one) => one.key === row.key) : undefined;
  const named = row.lane === "both";
  return (
    <Stack gap="sm">
      {laneText(row, said)}
      {objective && <ObjectiveMarks mark={objective} pending={pending} />}
      {actions.map((one) => (one.nested
        ? <div key={one.key} class="action-nested"><ActionLine line={one} /></div>
        : <ActionLine key={one.key} line={one} />))}
      {intents.map((one) => (
        <BotNote key={one.side} label={named ? t("r31.debrief.intent_of", { side: tFor("side", one.side) }) : t("r31.debrief.intent")} said={one.text.trim()} />
      ))}
    </Stack>
  );
}

const LOSS_OR_BLOCK_KINDS = new Set(["objective.lost", "origin.spent", "origins.spent"]);

export function lossOrBlock(row: Pick<TimelineRow, "kind" | "lane">): boolean {
  return row.lane === "both" && LOSS_OR_BLOCK_KINDS.has(row.kind);
}

export function factLines(facts: Fact[]): Fact[][] {
  const origin = facts.filter(([label]) => label === t("col.origin_ip"));
  const rest = facts.filter(([label]) => label !== t("col.origin_ip"));
  return [origin, rest].filter((line) => line.length > 0);
}

function laneText(row: TimelineRow, said: RowParts) {
  if (row.kind === "bot_note") {
    return <BotNote label={tFor("debrief.note", text(row, "note"))} said={text(row, "text")} />;
  }
  const command = row.kind === "command.run";
  const head = <Text strong={row.lane === "both" && row.kind !== "origin.switched"} mono={command} clamp={command} title={command ? said.main : undefined} tone={lossOrBlock(row) ? "danger" : undefined}>{said.main}</Text>;
  return (
    <>
      {head}
      {said.sub.map((line) => <Text key={line} small>{line}</Text>)}
      {factLines(said.facts).map((line, index) => <KeyValue key={index} inline items={line} />)}
      {said.rules.map((line) => <Text key={line} small mono>{line}</Text>)}
      {said.rulesMore && <Text small>{said.rulesMore}</Text>}
    </>
  );
}

interface TimelineProps {
  rows: TimelineRow[];
  marks: ObjectiveMark[];
  pending: boolean;
  endedBy: string;
}

function Timeline({ rows, marks, pending, endedBy }: TimelineProps) {
  const columns: Column<TimelineRow>[] = [
    { key: "at", label: t("debrief.col.at"), kind: "mono", cell: (row) => (row.under === true ? "" : clockSeconds(row.at)) },
    ...LANES.map((lane): Column<TimelineRow> => ({
      key: lane, label: t(`side.${lane}.team`), kind: "wrap", cell: (row) => laneCell(row, lane, marks, pending, endedBy, rows),
      span: (row) => ((row.lane === "both" || row.kind === "round.ended") && lane === LANES[0] ? LANES.length : 1),
    })),
  ];
  return (
    <Task title={t("debrief.timeline")}>
      <div class="debrief-timeline">
        <Table columns={columns} rows={rows} rowKey={(_, index) => index} variant="compact" />
      </div>
    </Task>
  );
}

function stepName(step: string | null | undefined): string {
  return step ? tFor("bot_step", step) : "";
}

function Bots({ bots }: { bots: BotLine[] }) {
  const staff = useSession().me?.is_staff === true;
  const columns: Column<BotLine>[] = [
    { key: "side", label: t("debrief.col.side"), kind: "nowrap", cell: (bot) => tFor("side", bot.side) },
    { key: "step", label: t("debrief.col.step"), kind: "nowrap", cell: (bot) => stepName(bot.step) },
    { key: "model", label: t("debrief.col.model"), kind: "mono", cell: (bot) => bot.model },
    {
      key: "exit", label: t("debrief.col.exit"), kind: "nowrap",
      cell: (bot) => (
        <Badges>
          <Text>{withStoppedEarly(bot, bot.exit ? botExitText(bot.exit) : tFor("bot_run", bot.status))}</Text>
          {bot.writing === true && <Badge tone="warn">{t("r31.debrief.writing")}</Badge>}
        </Badges>
      ),
    },
  ];
  if (staff) {
    columns.push(
      { key: "cost", label: t("debrief.col.cost"), kind: "end", cell: (bot) => (bot.cost_usd === null ? "" : t("debrief.cost", { cost: bot.cost_usd.toFixed(2) })) },
      { key: "turns", label: t("debrief.col.turns"), kind: "end", cell: (bot) => (bot.turns === null ? "" : count(bot.turns)) },
      { key: "refusals", label: t("debrief.col.refusals"), kind: "num", cell: (bot) => count(bot.refusals) },
    );
  }
  return (
    <Task title={t("debrief.bots")}>
      <Stack gap="sm">
        <Table columns={columns} rows={bots} rowKey={(bot) => bot.side} />
      </Stack>
    </Task>
  );
}

export function techniqueName(card: Pick<CardShown, "technique" | "name">): string {
  const key = `attack_technique.${card.technique}`;
  return hasString(key) ? t(key) : card.name;
}

function AttackCard({ card }: { card: CardShown }) {
  return (
    <Card pad="md">
      <CardHead title={t("debrief.card")}
        actions={<Button tone="link" small href={card.url} external>{t("debrief.card_link")}</Button>} />
      <Text strong tone="heading">{`${card.technique} ${techniqueName(card)}`}</Text>
    </Card>
  );
}

export function readsAgain(debrief: DebriefShown | null | undefined): boolean {
  return debrief?.pending === true || (debrief?.bots as BotLine[] | undefined ?? []).some((bot) => bot.writing === true);
}

export function marksWithSeconds(marks: ObjectiveMark[], score: ScoreShown | null | undefined): ObjectiveMark[] {
  const lost = score?.objectives?.lost ?? [];
  return marks.map((one) => {
    if (typeof one.response_seconds === "number") return one;
    const scored = lost.find((objective) => objective.key === one.key);
    return scored ? { ...one, response_seconds: responseSeconds(scored) } : one;
  });
}

export function DebriefReport({ debrief, side, endedBy = "", judgeAt = null }: { debrief: DebriefShown; side?: Side; endedBy?: string; judgeAt?: string | null }) {
  const bots = debrief.bots as BotLine[];
  const rows = underTheirRows(actionsBeforeSummaries(mistakesOnTheirTest(debrief.timeline as TimelineRow[])));
  const marks = marksWithSeconds(debrief.objectives as ObjectiveMark[], debrief.score as ScoreShown | null);
  return (
    <Stack gap="lg">
      {debrief.pending && <JudgeWait judgeAt={judgeAtOf(debrief as DebriefShown & JudgeTime) ?? judgeAt} />}
      {debrief.matchup !== "pvp" && <Bots bots={bots} />}
      {debrief.card && <AttackCard card={debrief.card} />}
      <Timeline rows={rows} marks={marks} pending={debrief.pending === true} endedBy={endedBy} />
      {debrief.score ? <ScoreReport score={{ ...(debrief.score as ScoreShown), pending: debrief.pending }} side={side} pendingShownAbove /> : null}
    </Stack>
  );
}

export function stepsLine(steps: Record<string, string | null | undefined>): string {
  return LANES.filter((side) => steps[side]).map((side) => `${tFor("side", side)} ${stepName(steps[side])}`).join(", ");
}

export function Debrief({ params }: PageProps) {
  const round = Number(params.round);
  const asked = usePlace().search.get("side");
  const side: Side | undefined = asked === "attack" || asked === "defence" ? asked : undefined;
  const shown = useResource("/api/rounds/{round_id}/debrief/", { params: { round_id: round } }, { refreshOn: { round, kinds: SCORE_EVENTS } });
  const debrief = shown.data;
  const ended = useResource("/api/rounds/{round_id}/", { params: { round_id: round } });
  useReadAgainWhilePending(readsAgain(debrief), shown.reload);
  useSettledWhenJudged(round, debrief !== undefined && !readsAgain(debrief));
  return (
    <AppPage title={t("page.debrief")} crumbs={[...rangeCrumbs(ended.data), { label: t("result.crumb"), href: to.result(round, side) }, { label: t("page.debrief") }]}>
      <Hero look={debrief ? matchupTileLook(debrief.matchup) : undefined} title={t("page.debrief")}
        actions={<Button tone="ghost" href={to.result(round, side)}>{t("result.crumb")}</Button>} />
      <PageBody>
        {shown.error?.has("round_running") && <Notice tone="warn">{t("debrief.running")}</Notice>}
        {shown.error && !shown.error.has("round_running") && <ErrorNotice error={shown.error} />}
        {!debrief && !shown.error && <Loading>{t("common.loading")}</Loading>}
        {debrief && <DebriefReport debrief={debrief} side={side} endedBy={ended.data ? endedByText(ended.data) : ""} judgeAt={judgeAtOf(ended.data as (typeof ended.data & JudgeTime) | undefined)} />}
      </PageBody>
    </AppPage>
  );
}
