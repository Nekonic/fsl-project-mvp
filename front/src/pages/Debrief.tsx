import type { Schemas } from "../api/client";
import { useResource, useSession } from "../api/hooks";
import { botExitText, withStoppedEarly } from "../botRun";
import { clockSeconds, count } from "../format";
import { to } from "../links";
import { SCORE_EVENTS, ScoreReport, useReadAgainWhilePending, useSettledWhenJudged } from "../panes/Score";
import type { Side } from "../panes/types";
import { usePlace } from "../router";
import { sideIcon } from "./Result";
import { endedByText, endedReason } from "./roundText";
import type { PageProps } from "../routes";
import { AppPage } from "../shell/AppPage";
import { hasString, t, tFor, type StringParams } from "../strings";
import {
  Badge, Badges, Button, Card, CardHead, ErrorNotice, Hero, Loading, Notice, PageBody, Stack, Table, Task, Text, type Column,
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
  if (row.kind === "tool.started" || row.kind === "tool.ended") params.ran = typeof row.case === "string" && row.case ? params.case : t("debrief.row.tool.run_number", { run: text(row, "run") });
  if (row.kind === "rule.tested") params.result = t(row.passed ? "debrief.test.passed" : "debrief.test.failed");
  if (row.kind === "round.ended") params.reason = endedReason(text(row, "reason"), endedBy);
  if (row.kind === "bot_note") {
    params.note = tFor("debrief.note", text(row, "note"));
    params.text = text(row, "text");
  }
  if (typeof row.count === "number") params.count = count(row.count);
  if (typeof row.alerts === "number") params.alerts = count(row.alerts);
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
    const said = {
      engine: engineOf(row), count: count(Number(row.count)), requests: count(Number(row.requests)), blocked: count(Number(row.blocked)),
    };
    const origin = text(row, "origin");
    return origin ? t("r31.debrief.row.alerts_requests_from", { ...said, origin }) : t("r23.debrief.row.alerts_requests", said);
  }
  const said = eventText(row, marks, pending, endedBy);
  if (row.kind !== "alerts" || accessRefusal(row) || typeof row.blocked !== "number" || row.blocked < 1) return said;
  return `${said}${t("debrief.row.alerts_blocked", { blocked: count(row.blocked) })}`;
}

function eventText(row: TimelineRow, marks: ObjectiveMark[], pending: boolean, endedBy: string): string {
  const params = paramsOf(row, marks, pending, endedBy);
  if (row.kind === "objective.lost" && row.penalty === true) return t("debrief.row.objective.lost_by_penalty", params);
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

export interface IntentLine {
  side: string;
  text: string;
}

export function intentsOf(row: TimelineRow): IntentLine[] {
  if (!Array.isArray(row.intents)) return [];
  return (row.intents as IntentLine[]).filter((one) => one && typeof one.text === "string" && one.text.trim() !== "");
}

export function rowId(row: TimelineRow): string | null {
  return typeof row.id === "string" && row.id ? row.id : null;
}

export function takenIds(row: TimelineRow): string[] {
  if (row.kind !== "objective.lost") return [];
  if (typeof row.taken_by === "string" && row.taken_by) return [row.taken_by];
  return [];
}

export function objectivesTakenBy(row: TimelineRow, rows: TimelineRow[]): string[] {
  const id = rowId(row);
  if (!id) return [];
  const names: string[] = [];
  for (const lost of rows.filter((one) => takenIds(one).includes(id))) {
    const together = Array.isArray(lost.taken_with) ? (lost.taken_with as Array<{ key?: unknown; name?: unknown }>) : [];
    const named = together.length ? together.map((one) => String(one.name ?? one.key ?? "")) : [text(lost, "name")];
    for (const name of named) if (name && !names.includes(name)) names.push(name);
  }
  return names;
}

export function takenByLine(row: TimelineRow, rows: TimelineRow[]): string | null {
  const taken = objectivesTakenBy(row, rows);
  if (!taken.length) return null;
  return t("r31.debrief.achieved", { objectives: taken.join(", ") });
}

export interface FreeActionLine {
  key: string;
  text: string;
}

export function freeActionLines(row: TimelineRow): FreeActionLine[] {
  if (row.kind !== "free_actions" || !Array.isArray(row.actions)) return [];
  return row.actions.map((one: unknown, index: number): FreeActionLine | null => {
    if (typeof one === "string") return one.trim() ? { key: `${index}`, text: one.trim() } : null;
    if (!one || typeof one !== "object") return null;
    const named = one as Record<string, unknown>;
    if (typeof named.command === "string" && named.command) return { key: `${index}`, text: named.command };
    if (typeof named.tool === "string" && named.tool) return { key: `${index}`, text: named.tool };
    const said = [named.method, named.path].filter((part) => typeof part === "string" && part).join(" ");
    return said ? { key: `${index}`, text: said } : null;
  }).filter((line: FreeActionLine | null): line is FreeActionLine => line !== null);
}

function ObjectiveMarks({ mark: objective, pending }: { mark: ObjectiveMark | undefined; pending: boolean }) {
  if (!objective || pending) return null;
  return (
    <Badges>
      <Badge tone={objective.detected ? "info" : "neutral"}>{t("r24.objective.detected", { mark: mark(objective.detected) })}</Badge>
      <Badge tone={objective.responded ? "info" : "neutral"}>{t("r24.objective.responded", { mark: mark(objective.responded) })}</Badge>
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

function laneCell(row: TimelineRow, lane: string, marks: ObjectiveMark[], pending: boolean, endedBy: string, rows: TimelineRow[]) {
  if (row.lane !== lane && row.lane !== "both" && row.kind !== "round.ended") return null;
  const said = rowText(row, marks, pending, endedBy);
  const intents = intentsOf(row);
  const taken = takenByLine(row, rows);
  const actions = freeActionLines(row);
  const objective = row.kind === "objective.lost" && row.penalty !== true ? marks.find((one) => one.key === row.key) : undefined;
  if (!intents.length && !taken && !actions.length && !objective) return laneText(row, said);
  const named = row.lane === "both";
  return (
    <Stack gap="sm">
      {laneText(row, said)}
      {objective && <ObjectiveMarks mark={objective} pending={pending} />}
      {actions.map((one) => <Text key={one.key} mono small>{one.text}</Text>)}
      {taken && <Text small>{taken}</Text>}
      {intents.map((one) => (
        <BotNote key={one.side} label={named ? t("r31.debrief.intent_of", { side: tFor("side", one.side) }) : t("r31.debrief.intent")} said={one.text.trim()} />
      ))}
    </Stack>
  );
}

function laneText(row: TimelineRow, said: string) {
  if (row.kind === "bot_note") return <Text small tone={row.note === "refused" || row.note === "denied" ? "warn" : undefined}>{said}</Text>;
  if (row.kind === "round.ended") return <div class="lane-shared"><Text strong>{said}</Text></div>;
  if (row.lane === "both") return <Text strong tone="danger">{said}</Text>;
  const rules = matchedRuleLines(row);
  if (rules.length) {
    return (
      <Stack gap="sm">
        <Text>{said}</Text>
        {rules.map((line) => <Text key={line} small mono>{line}</Text>)}
      </Stack>
    );
  }
  return <Text>{said}</Text>;
}

interface TimelineProps {
  rows: TimelineRow[];
  marks: ObjectiveMark[];
  pending: boolean;
  endedBy: string;
}

function Timeline({ rows, marks, pending, endedBy }: TimelineProps) {
  const columns: Column<TimelineRow>[] = [
    { key: "at", label: t("debrief.col.at"), kind: "mono", cell: (row) => clockSeconds(row.at) },
    ...LANES.map((lane): Column<TimelineRow> => ({
      key: lane, label: t(`side.${lane}.team`), kind: "wrap", cell: (row) => laneCell(row, lane, marks, pending, endedBy, rows),
      span: (row) => ((row.lane === "both" || row.kind === "round.ended") && lane === LANES[0] ? LANES.length : 1),
    })),
  ];
  return (
    <Task title={t("debrief.timeline")}>
      <Table columns={columns} rows={rows} rowKey={(_, index) => index} variant="compact" />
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

export function DebriefReport({ debrief, side, endedBy = "" }: { debrief: DebriefShown; side?: Side; endedBy?: string }) {
  const bots = debrief.bots as BotLine[];
  const rows = actionsBeforeSummaries(debrief.timeline as TimelineRow[]);
  const marks = debrief.objectives as ObjectiveMark[];
  return (
    <Stack gap="lg">
      {debrief.pending && <Notice tone="warn">{t("debrief.pending")}</Notice>}
      {debrief.matchup !== "pvp" && <Bots bots={bots} />}
      {debrief.card && <AttackCard card={debrief.card} />}
      <Timeline rows={rows} marks={marks} pending={debrief.pending === true} endedBy={endedBy} />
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
  return (
    <AppPage title={t("page.debrief")} crumbs={[{ label: name, href: to.result(round, side) }, { label: t("page.debrief") }]}>
      <Hero icon={sideIcon(side)} title={`${t("page.debrief")} · ${name}`}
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
