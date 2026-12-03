import type { Schemas } from "../api/client";
import { useResource, useSession } from "../api/hooks";
import { botExitText, withStoppedEarly } from "../botRun";
import { clockSeconds, count, ro } from "../format";
import { to } from "../links";
import { ATTACK_BOT_MATCHUP, SCORE_EVENTS, ScoreReport, useReadAgainWhilePending, useSettledWhenJudged } from "../panes/Score";
import type { Side } from "../panes/types";
import { usePlace } from "../router";
import { sideIcon } from "./Result";
import { endedByText, endedReason } from "./roundText";
import type { PageProps } from "../routes";
import { AppPage } from "../shell/AppPage";
import { hasString, t, tFor, type StringKey, type StringParams } from "../strings";
import {
  Button, Card, CardHead, Code, ErrorNotice, Hero, Loading, Notice, PageBody, Stack, Table, Task, Text, type Column,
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
  closing: string;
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
}

const LANES = ["attack", "defence"] as const;
function text(row: TimelineRow, field: string): string {
  const value = row[field];
  return value === null || value === undefined || value === "" ? "—" : String(value);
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
  if (row.kind === "tool.started" || row.kind === "tool.ended") params.ran = typeof row.case === "string" && row.case ? params.case : t("debrief.row.tool.run_number", { run: text(row, "run") });
  if (row.kind === "rule.tested") params.result = t(row.passed ? "debrief.test.passed" : "debrief.test.failed");
  if (row.kind === "origin.switched") params.ro = ro(text(row, "ip"));
  if (row.kind === "round.ended") params.reason = endedReason(text(row, "reason"), endedBy);
  if (row.kind === "bot_note") {
    params.note = tFor("debrief.note", text(row, "note"));
    params.text = text(row, "text");
  }
  if (typeof row.count === "number") params.count = count(row.count);
  if (typeof row.alerts === "number") params.alerts = count(row.alerts);
  const objective = row.kind === "objective.lost" ? marks.find((one) => one.key === row.key) : undefined;
  if (objective && row.penalty !== true) params.name = `${text(row, "name")} · ${pending ? t("debrief.marks_pending") : t("debrief.marks", { detected: mark(objective.detected), responded: mark(objective.responded) })}`;
  if (row.kind === "defence.mistake") {
    params.mistake = mistakesOf(row).map((one) => tFor("debrief.mistake", one)).join(t("mistakes.and"));
    params.left = text(row, "left");
  }
  return params;
}

function mistakesOf(row: TimelineRow): string[] {
  const named = Array.isArray(row.mistakes) && row.mistakes.length ? row.mistakes.map(String) : [text(row, "mistake")];
  return named.map((mistake) => (mistake === "benign_refused" && row.engine === "ids" ? "benign_alerted" : mistake));
}

const HTTP_STATUS = /^\d{3}$/;

export function accessRefusal(row: TimelineRow): boolean {
  const rule = typeof row.rule === "string" ? row.rule : "";
  return row.kind === "alerts" && row.engine === "waf" && HTTP_STATUS.test(rule)
    && typeof row.signature === "string" && row.signature.startsWith(`${rule} `);
}

export const GIVEN_UP_BY = "player";

function forcedSwitch(row: TimelineRow): boolean {
  return row.forced === true || (typeof row.by === "string" && row.by !== "" && row.by !== GIVEN_UP_BY);
}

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
}

function requestGroup(row: TimelineRow): MatchedRule[] | null {
  if (row.kind !== "alerts" || row.engine !== "waf" || accessRefusal(row)) return null;
  if (!Array.isArray(row.matched) || !row.matched.length || typeof row.requests !== "number" || typeof row.blocked !== "number") return null;
  return row.matched.map((one: { rule?: unknown; signature?: unknown }) => ({ rule: String(one.rule ?? ""), signature: String(one.signature ?? "") }));
}

export function matchedRuleLines(row: TimelineRow): string[] {
  return (requestGroup(row) ?? []).map((one) => (one.rule && one.rule !== one.signature
    ? t("r23.debrief.row.alerts_rule", { rule: one.rule, signature: one.signature })
    : one.signature));
}

export function rowText(row: TimelineRow, marks: ObjectiveMark[] = [], pending = false, endedBy = ""): string {
  if (requestGroup(row)) {
    return t("r23.debrief.row.alerts_requests", {
      engine: engineOf(row), count: count(Number(row.count)), requests: count(Number(row.requests)), blocked: count(Number(row.blocked)),
    });
  }
  const said = eventText(row, marks, pending, endedBy);
  if (row.kind !== "alerts" || accessRefusal(row) || typeof row.blocked !== "number" || row.blocked < 1) return said;
  return `${said}${t("debrief.row.alerts_blocked", { blocked: count(row.blocked) })}`;
}

function eventText(row: TimelineRow, marks: ObjectiveMark[], pending: boolean, endedBy: string): string {
  const params = paramsOf(row, marks, pending, endedBy);
  if (row.kind === "objective.lost" && row.penalty === true) return t("debrief.row.objective.lost_by_penalty", params);
  if (row.kind === "origin.switched" && forcedSwitch(row)) return t("r24.debrief.row.origin.switched_forced", params);
  if (row.kind === "origin.spent" && row.by === GIVEN_UP_BY) return t("debrief.row.origin.given_up", params);
  if (row.kind === "tool.ended" && typeof row.stopped_by === "string" && row.stopped_by) {
    return tFor("debrief.row.tool.stopped_by", row.stopped_by, params, "debrief.row.tool.ended");
  }
  if (row.kind === "commands.stopped") {
    return typeof row.until === "string" && row.until
      ? t("debrief.row.commands.stopped", { ...params, until: clockSeconds(row.until) })
      : t("debrief.row.commands.stopped_to_end", params);
  }
  if (row.kind === "free_actions" && typeof row.until === "string" && typeof row.at === "string"
    && clockSeconds(row.until) !== clockSeconds(row.at)) {
    return t("debrief.row.free_actions_span", { ...params, until: clockSeconds(row.until) });
  }
  if (row.kind === "loot.refused") return tFor("debrief.row.loot.refused", text(row, "reason"), params, "debrief.row.loot.refused");
  if (row.kind === "origin.spent") return tFor("debrief.row.origin.spent_by", text(row, "by"), params, "debrief.row.origin.spent");
  if (accessRefusal(row)) return t("debrief.row.access_refusals", { ...params, status: text(row, "rule") });
  if (row.kind === "alerts" && (typeof row.rule !== "string" || !row.rule)) return t("debrief.row.alerts.no_rule", params);
  if (row.kind === "alerts" && typeof row.rules === "number" && row.rules > 1) {
    return t("debrief.row.alerts_rules", { ...params, others: count(row.rules - 1) });
  }
  return tFor("debrief.row", row.kind, params);
}

function laneCell(row: TimelineRow, lane: string, marks: ObjectiveMark[], pending: boolean, endedBy: string) {
  if (row.lane !== lane && row.lane !== "both") return null;
  const said = rowText(row, marks, pending, endedBy);
  const intent = typeof row.intent === "string" && row.intent.trim() ? row.intent.trim() : "";
  if (!intent) return laneText(row, said);
  return (
    <Stack gap="sm">
      {laneText(row, said)}
      <Text small tone="muted">{intent}</Text>
    </Stack>
  );
}

function laneText(row: TimelineRow, said: string) {
  if (row.kind === "bot_note") return <Text small tone={row.note === "refused" || row.note === "denied" ? "warn" : "muted"}>{said}</Text>;
  if (row.kind === "round.ended") return <Text strong>{said}</Text>;
  if (row.lane === "both") return <Text strong tone="danger">{said}</Text>;
  const rules = matchedRuleLines(row);
  if (rules.length) {
    return (
      <Stack gap="sm">
        <Text>{said}</Text>
        {rules.map((line) => <Text key={line} small mono tone="muted">{line}</Text>)}
      </Stack>
    );
  }
  return <Text>{said}</Text>;
}

export function timelineLead(matchup: string | undefined): StringKey {
  return matchup === ATTACK_BOT_MATCHUP ? "debrief.timeline_lead.bot" : "debrief.timeline_lead";
}

const GROUPED_KINDS = ["free_actions"];
const BOT_GROUPED_KINDS = ["free_actions", "case", "tool.started"];

export function timelineLeadShown(matchup: string | undefined, rows: TimelineRow[]): boolean {
  const kinds = matchup === ATTACK_BOT_MATCHUP ? BOT_GROUPED_KINDS : GROUPED_KINDS;
  return rows.some((row) => kinds.includes(row.kind));
}

interface TimelineProps {
  rows: TimelineRow[];
  marks: ObjectiveMark[];
  pending: boolean;
  matchup?: string;
  endedBy: string;
}

function Timeline({ rows, marks, pending, matchup, endedBy }: TimelineProps) {
  const columns: Column<TimelineRow>[] = [
    { key: "at", label: t("debrief.col.at"), kind: "mono", cell: (row) => clockSeconds(row.at) },
    ...LANES.map((lane): Column<TimelineRow> => ({
      key: lane, label: t(`side.${lane}.team`), kind: "wrap", cell: (row) => laneCell(row, lane, marks, pending, endedBy),
      span: (row) => (row.lane === "both" && lane === LANES[0] ? LANES.length : 1),
    })),
  ];
  return (
    <Task title={t("debrief.timeline")}>
      <Stack gap="sm">
        {timelineLeadShown(matchup, rows) && <Text tone="muted" small>{t(timelineLead(matchup))}</Text>}
        <Table columns={columns} rows={rows} rowKey={(_, index) => index} variant="compact" empty={t("debrief.timeline_none")} />
      </Stack>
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
    { key: "exit", label: t("debrief.col.exit"), kind: "nowrap", cell: (bot) => withStoppedEarly(bot, bot.exit ? botExitText(bot.exit) : tFor("bot_run", bot.status)) },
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
      <Stack gap="sm">
        <Text strong tone="heading">{`${card.technique} ${techniqueName(card)}`}</Text>
        <Text tone="muted" small>{t("debrief.card_lead")}</Text>
      </Stack>
    </Card>
  );
}

function closingMissing(bot: BotLine): StringKey {
  if (bot.writing) return "debrief.closing_writing";
  return bot.refusals > 0 ? "debrief.closing_refused" : "debrief.closing_none";
}

export function readsAgain(debrief: DebriefShown | null | undefined): boolean {
  return debrief?.pending === true || (debrief?.bots as BotLine[] | undefined ?? []).some((bot) => bot.writing === true);
}

function Closing({ bots }: { bots: BotLine[] }) {
  if (!bots.length) return null;
  return (
    <Card pad="md">
      <CardHead title={t("debrief.closing")} />
      <Stack gap="sm">
        {bots.map((bot) => (
          <Stack key={bot.side} gap="sm">
            <Text strong small>{[tFor("side", bot.side), stepName(bot.step)].filter(Boolean).join(" · ")}</Text>
            {bot.closing.trim() ? <Code wrap>{bot.closing}</Code> : <Text tone="faint">{t(closingMissing(bot))}</Text>}
          </Stack>
        ))}
      </Stack>
    </Card>
  );
}

interface IntentLine {
  row: number | string;
  text: string;
}

function rowId(row: TimelineRow, index: number): number | string {
  return typeof row.id === "number" || typeof row.id === "string" ? row.id : index;
}

export function withIntents(timeline: TimelineRow[], intents: unknown): TimelineRow[] {
  const given = Array.isArray(intents) ? (intents as IntentLine[]).filter((one) => one && typeof one.text === "string" && one.text.trim()) : [];
  if (!given.length) return timeline;
  const byRow = new Map<string, string[]>();
  for (const one of given) byRow.set(String(one.row), [...(byRow.get(String(one.row)) ?? []), one.text.trim()]);
  return timeline.map((row, index) => {
    const lines = byRow.get(String(rowId(row, index)));
    return lines ? { ...row, intent: [typeof row.intent === "string" ? row.intent : "", ...lines].filter(Boolean).join(" · ") } : row;
  });
}

export function hasIntents(rows: TimelineRow[]): boolean {
  return rows.some((row) => typeof row.intent === "string" && row.intent.trim() !== "");
}

export function DebriefReport({ debrief, side, endedBy = "" }: { debrief: DebriefShown; side?: Side; endedBy?: string }) {
  const bots = debrief.bots as BotLine[];
  const timeline = withIntents(debrief.timeline as TimelineRow[], (debrief as { intents?: unknown }).intents);
  const rows = actionsBeforeSummaries(timeline);
  const marks = debrief.objectives as ObjectiveMark[];
  return (
    <Stack gap="lg">
      {debrief.pending && <Notice tone="warn">{t("debrief.pending")}</Notice>}
      {debrief.matchup !== "pvp" && <Bots bots={bots} />}
      {debrief.card && <AttackCard card={debrief.card} />}
      {!hasIntents(timeline) && <Closing bots={bots} />}
      <Timeline rows={rows} marks={marks} pending={debrief.pending === true} matchup={debrief.matchup} endedBy={endedBy} />
      {debrief.score ? <ScoreReport score={{ ...(debrief.score as ScoreShown), pending: debrief.pending }} side={side} pendingShownAbove /> : null}
    </Stack>
  );
}

export function stepsLine(steps: Record<string, string | null | undefined>): string {
  return LANES.filter((side) => steps[side]).map((side) => `${tFor("side", side)} ${stepName(steps[side])}`).join(" · ");
}

export function Debrief({ params }: PageProps) {
  const round = Number(params.round);
  const asked = usePlace().search.get("side");
  const side: Side | undefined = asked === "attack" || asked === "defence" ? asked : undefined;
  const shown = useResource("/api/rounds/{round_id}/debrief/", { params: { round_id: round } }, { refreshOn: { round, kinds: SCORE_EVENTS } });
  const name = t("round.name", { round });
  const debrief = shown.data;
  const ended = useResource("/api/rounds/{round_id}/", debrief ? { params: { round_id: round } } : null);
  useReadAgainWhilePending(readsAgain(debrief), shown.reload);
  useSettledWhenJudged(round, debrief !== undefined && !readsAgain(debrief));
  const lead = debrief ? [[tFor("matchup", debrief.matchup), stepsLine(debrief.steps)].filter(Boolean).join(" · ")] : [];
  return (
    <AppPage title={t("page.debrief")} crumbs={[{ label: name, href: to.result(round, side) }, { label: t("page.debrief") }]}>
      <Hero icon={sideIcon(side)} title={`${t("page.debrief")} · ${name}`} lead={lead}
        actions={<Button tone="ghost" href={to.result(round, side)}>{t("result.crumb")}</Button>} />
      <PageBody>
        {shown.error?.has("round_running") && <Notice tone="warn">{t("debrief.running")}</Notice>}
        {shown.error && !shown.error.has("round_running") && <ErrorNotice error={shown.error} />}
        {!debrief && !shown.error && <Loading>{t("common.loading")}</Loading>}
        {debrief && <DebriefReport debrief={debrief} side={side} endedBy={ended.data ? endedByText(ended.data) : ""} />}
      </PageBody>
    </AppPage>
  );
}
