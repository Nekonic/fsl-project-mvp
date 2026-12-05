import { useCallback, useEffect, useRef, useState } from "preact/hooks";
import { useElapsedSeconds } from "../elapsed";
import { api, ApiError, type Schemas } from "../api/client";
import { followNow } from "../api/follow";
import { useRoundOver } from "../console/roundOver";
import { caseLabel, count } from "../format";
import { addressList } from "./Mistakes";
import { hearMistakesLeft } from "../roundMemory";
import { t, tFor, type StringKey } from "../strings";
import { Badge, Badges, Button, Code, ErrorNotice, Notice, PaneSection, Parts, Stack, Stat, Stats, Table, Text, type BadgeTone, type Column } from "../ui";
import type { Engine } from "./RuleVersions";


export type ReplayedCase = Schemas["ReplayedCase"];
export type RuleTestResult = Omit<Schemas["RuleTestResult"], "cases"> & {
  cases: ReplayedCase[];
};
export type RuleCheck = Schemas["RuleCheck"];

export interface RuleProblem {
  path: string;
  code: string;
  line?: number | null;
  message?: string;
}

export interface AppliedNow {
  version: number;
  applied_at: string;
  same_as_tested: boolean;
}

const TEST_PROGRESS_TICK_MS = 1_000;
const REQUEST_ONLY_PATHS = new Set(["", "base_version", "tested", "cases"]);

export function fileName(path: string): string {
  return path.split("/").pop() ?? path;
}

export function deniedRow(row: ReplayedCase): boolean {
  return row.denied === true;
}

export function caught(row: ReplayedCase): boolean {
  if (deniedRow(row)) return true;
  return row.refused === null ? row.alerted : row.refused;
}

function caughtKey(waf: boolean, on: boolean, malicious = false): StringKey {
  if (waf && on) return "rule_test.refused";
  if (waf) return malicious ? "rule_test.missed" : "rule_test.let_through";
  return on ? "rule_test.alerted" : "rule_test.no_alert";
}

function caughtTone(malicious: boolean, on: boolean): BadgeTone {
  if (malicious) return on ? "ok" : "neutral";
  return on ? "danger" : "ok";
}

export function CaughtBadge({ row }: { row: ReplayedCase }) {
  if (deniedRow(row)) return <Badge tone={row.malicious ? "ok" : "danger"}>{t("r30.rule_test.deny")}</Badge>;
  const on = caught(row);
  return <Badge tone={caughtTone(row.malicious, on)}>{t(caughtKey(row.refused !== null, on, row.malicious))}</Badge>;
}

function ChangeBadge({ on, waf, malicious, denied = false }: { on: boolean; waf: boolean; malicious: boolean; denied?: boolean }) {
  return <Badge tone="neutral">{denied ? t("r30.rule_test.deny") : t(caughtKey(waf, on, malicious))}</Badge>;
}

export type CaseKindKey = "case_kind.attack" | "case_kind.tool" | "r25.case_kind.probe" | "case_kind.benign";

type CaseKind = ReplayedCase["kind"];

const CASE_KIND_ORDER: CaseKind[] = ["attack", "tool", "probe", "benign"];

const CASE_KIND_WORD: Record<CaseKind, CaseKindKey> = {
  attack: "case_kind.attack", tool: "case_kind.tool", probe: "r25.case_kind.probe", benign: "case_kind.benign",
};

const CASE_KIND_ALERTED: Record<CaseKind, StringKey> = {
  attack: "rule_test.count.attack_alerted", tool: "r52.rule_test.count.tool_alerted",
  probe: "r26.rule_test.count.probe_alerted", benign: "rule_test.count.benign_alerted",
};

export function caseKindOf(row: ReplayedCase): CaseKindKey {
  return CASE_KIND_WORD[row.kind];
}

function Corroboration({ row }: { row: ReplayedCase }) {
  if (row.corroborated === null || !row.alerts.length) return null;
  if (row.corroborated) return <Text tone="ok">{t("corroborated.yes")}</Text>;
  return (
    <Stack gap="sm">
      <Text tone="warn">{t("corroborated.no")}</Text>
      {row.expect && <Text small>{t("corroborated.expect", { expect: row.expect })}</Text>}
    </Stack>
  );
}

export interface AlertGroup {
  rule: string;
  signature: string;
  count: number;
}

export function alertGroups(alerts: ReplayedCase["alerts"]): AlertGroup[] {
  const byRule = new Map<string, AlertGroup>();
  for (const alert of alerts) {
    const key = JSON.stringify([alert.rule, alert.signature]);
    const held = byRule.get(key);
    if (held) held.count += 1;
    else byRule.set(key, { rule: String(alert.rule), signature: alert.signature, count: 1 });
  }
  return [...byRule.values()].sort((one, other) => other.count - one.count);
}

function CaseAlerts({ row }: { row: ReplayedCase }) {
  if (!row.alerts.length) return null;
  return (
    <Stack gap="sm">
      {alertGroups(row.alerts).map((group) => (
        <span key={`${group.rule}-${group.signature}`}>
          <Text mono>{group.rule}</Text> <Text>{group.signature}</Text>
          {" "}<Text strong>{t("r53.rule_test.rule_matches", { count: count(group.count) })}</Text>
        </span>
      ))}
    </Stack>
  );
}

export function requestText(request: NonNullable<ReplayedCase["request"]>): string {
  const head = `${request.method} ${request.path}`;
  const lines = [head, ...(request.host ? [`Host: ${request.host}`] : []), ...(request.body ? ["", request.body] : [])];
  return lines.join("\n");
}

function RefusedRequest({ row }: { row: ReplayedCase }) {
  if (!row.request) return null;
  return (
    <details class="case-request">
      <summary>{t("rule_test.refused_request")}</summary>
      <Code wrap>{requestText(row.request)}</Code>
    </details>
  );
}

const CASE_COLUMNS: Column<ReplayedCase>[] = [
  { key: "case", label: t("rule_test.col.item"), kind: "strong", cell: (row) => caseLabel(row) },
  {
    key: "result", label: t("col.result"),
    cell: (row) => (
      <Badges>
        <CaughtBadge row={row} />
        {row.recorded_run && <Badge tone="neutral">{t("rule_test.recorded_run")}</Badge>}
        <RefusedRequest row={row} />
      </Badges>
    ),
  },
  { key: "corroborated", label: t("col.corroborated"), cell: (row) => <Corroboration row={row} /> },
  { key: "alerts", label: t("col.alerts"), kind: "wrap", cell: (row) => <CaseAlerts row={row} /> },
];

export function shownCases(cases: ReplayedCase[]): ReplayedCase[] {
  return [...cases.filter((row) => row.malicious), ...cases.filter((row) => !row.malicious)];
}

type AttackerRequestLine = NonNullable<NonNullable<RuleTestResult["attacker_requests"]>["lines"]>[number];

const REQUEST_OUTCOME_WORD: Record<AttackerRequestLine["outcome"], StringKey> = {
  refused: "rule_test.refused",
  denied: "r30.rule_test.deny",
  passed: "rule_test.missed",
};

const REQUEST_OUTCOME_TONE: Record<AttackerRequestLine["outcome"], BadgeTone> = { refused: "ok", denied: "ok", passed: "neutral" };

export function attackerRequestLines(result: Pick<RuleTestResult, "attacker_requests">): AttackerRequestLine[] {
  const requests = result.attacker_requests;
  if (requests?.lines?.length) return requests.lines;
  return (requests?.passed_requests ?? []).map((one) => ({ ...one, outcome: "passed" as const }));
}

function requestLineText(row: AttackerRequestLine): string {
  return `${row.method} ${row.host ?? ""}${row.path}`;
}

export function AttackerRequestRows({ result }: { result: Pick<RuleTestResult, "attacker_requests"> }) {
  const rows = attackerRequestLines(result);
  if (!rows.length) return null;
  const rest = result.attacker_requests?.rest ?? 0;
  const columns: Column<AttackerRequestLine>[] = [
    { key: "request", label: t("r40.rule_test.section.attacker"), kind: "cut", cell: (row) => <Text mono>{requestLineText(row)}</Text>, title: requestLineText },
    { key: "result", label: t("col.result"), cell: (row) => <Badge tone={REQUEST_OUTCOME_TONE[row.outcome]}>{t(REQUEST_OUTCOME_WORD[row.outcome])}</Badge> },
    { key: "count", label: "", kind: "num", cell: (row) => t("r37.rule_test.passed_request_count", { count: count(row.count) }) },
  ];
  return (
    <Stack gap="sm">
      <Table columns={columns} rows={rows} rowKey={(row) => `${row.outcome} ${requestLineText(row)}`} variant="grid" />
      {rest > 0 && <Text>{t("r33.debrief.more_actions", { count: count(rest) })}</Text>}
    </Stack>
  );
}

const FILLED_ONLY: Record<string, (row: ReplayedCase) => boolean> = {
  corroborated: (row) => row.corroborated !== null && row.alerts.length > 0,
  alerts: (row) => row.alerts.length > 0,
};

export function caseColumns(cases: ReplayedCase[]): Column<ReplayedCase>[] {
  return CASE_COLUMNS.filter((column) => {
    const filled = FILLED_ONLY[column.key];
    return !filled || cases.some(filled);
  });
}

export interface KindHead {
  head: CaseKind;
}

export type TestLine = ReplayedCase | KindHead;

function isHead(line: TestLine): line is KindHead {
  return "head" in line;
}

export function linesByKind(cases: ReplayedCase[]): TestLine[] {
  const lines: TestLine[] = [];
  for (const kind of CASE_KIND_ORDER) {
    const rows = cases.filter((row) => row.kind === kind);
    if (rows.length) lines.push({ head: kind }, ...rows);
  }
  return lines;
}

export function RuleTestTable({ cases }: { cases: ReplayedCase[] }) {
  const columns = caseColumns(cases);
  const lined: Column<TestLine>[] = columns.map((column, index) => ({
    key: column.key,
    label: column.label,
    kind: column.kind,
    cell: (line, at) => (isHead(line) ? (index === 0 ? <Text strong tone="heading">{t(CASE_KIND_WORD[line.head])}</Text> : null) : column.cell(line, at)),
    span: index === 0 ? (line) => (isHead(line) ? columns.length : 1) : undefined,
  }));
  return <Table columns={lined} rows={linesByKind(cases)} rowKey={(line) => (isHead(line) ? `head:${line.head}` : line.case)} variant="grid" />;
}

type AppliedChange = RuleTestResult["against_applied"][number];

function AgainstApplied({ changes, cases, engine }: { changes: RuleTestResult["against_applied"]; cases: ReplayedCase[]; engine: Engine }) {
  const shown = new Set(shownCases(cases).map((row) => row.case));
  const listed = changes.filter((change) => shown.has(change.case));
  if (!listed.length) return null;
  const waf = engine === "waf";
  const benign = new Set(cases.filter((row) => !row.malicious).map((row) => row.case));
  const columns: Column<AppliedChange>[] = [
    { key: "case", label: t("rule_test.against_applied"), kind: "strong", cell: (change) => caseLabel(change) },
    {
      key: "change", label: "",
      cell: (change) => (
        <Badges>
          <ChangeBadge on={change.was} waf={waf} malicious={!benign.has(change.case)} denied={change.was_denied === true} />
          <Text>→</Text>
          <ChangeBadge on={change.now} waf={waf} malicious={!benign.has(change.case)} denied={change.now_denied === true} />
        </Badges>
      ),
    },
  ];
  return <Table columns={columns} rows={listed} rowKey={(change) => change.case} variant="grid" />;
}

export function Untested({ untested }: { untested: RuleTestResult["untested"] }) {
  if (!untested.length) return null;
  const reasons = [...new Set(untested.map((one) => one.reason))];
  return (
    <PaneSection title={t("rule_test.untested")}>
      {reasons.map((reason) => (
        <Stack key={reason} gap="sm">
          {reason !== "tool_case" && <Text>{tFor("rule_test.untested", reason)}</Text>}
          {untested.filter((one) => one.reason === reason).map((one) => <Text key={one.case} tone="heading">{caseLabel(one)}</Text>)}
        </Stack>
      ))}
    </PaneSection>
  );
}

type ToolRunsShown = NonNullable<RuleTestResult["untested_tools"]>[number] & { denied?: number | boolean | null };

export function deniedRuns(one: ToolRunsShown): number {
  if (typeof one.denied === "number") return Math.min(one.runs, Math.max(0, one.denied));
  return one.denied === true ? one.runs : 0;
}

function ToolRunLines({ title, lines, reason = "" }: { title: string; lines: Array<{ tool: string; runs: number }>; reason?: string }) {
  if (!lines.length) return null;
  return (
    <PaneSection title={title}>
      <Stack gap="sm">
        {reason && <Text>{reason}</Text>}
        {lines.map((one) => <Text key={one.tool}>{t("r26.rule_test.tool_runs", { tool: one.tool, runs: count(one.runs) })}</Text>)}
      </Stack>
    </PaneSection>
  );
}

export function UntestedTools({ tools, engine = "waf" }: { tools: ToolRunsShown[]; engine?: Engine }) {
  const denied = tools.map((one) => ({ tool: one.tool, runs: deniedRuns(one) })).filter((one) => one.runs > 0);
  const untested = tools.map((one) => ({ tool: one.tool, runs: one.runs - deniedRuns(one) })).filter((one) => one.runs > 0);
  return (
    <>
      <ToolRunLines title={t("r33.rule_test.denied_tools")} lines={denied} />
      <ToolRunLines title={t("r42.rule_test.section.tool_runs")} lines={untested} reason={t(engine === "ids" ? "r53.rule_test.untested_runs.ids" : "r56.rule_test.untested_runs.waf")} />
    </>
  );
}

export function RuleProblems({ problems }: { problems: RuleProblem[] }) {
  if (!problems.length) return null;
  const codes = [...new Set(problems.map((problem) => problem.code))];
  return (
    <Stack gap="sm">
      {codes.map((code) => (
        <Notice key={code} tone="danger" title={tFor("error", code, undefined, "error.unknown")}>
          <Stack gap="sm">
            {problems.filter((problem) => problem.code === code && (problem.message || problem.line)).map((problem, index) => (
              <Text key={index} mono small>
                <Parts items={[problem.path.startsWith("/") ? fileName(problem.path) : "", problem.line ? t("error.at_line", { line: problem.line, message: problem.message ?? "" }) : problem.message].filter(Boolean)} />
              </Text>
            ))}
          </Stack>
        </Notice>
      ))}
    </Stack>
  );
}

export interface RuleTestSectionProps {
  result: RuleTestResult | undefined;
  stale: boolean;
  engine: Engine;
  ended?: boolean;
  staleShownAbove?: boolean;
}

export function benignTitles(result: RuleTestResult, names: string[]): string {
  const titled = new Map<string, string>();
  for (const line of [...result.untested, ...result.cases]) titled.set(line.case, caseLabel(line));
  return names.map((name) => titled.get(name) ?? name).join(", ");
}

function passedKey(engine: Engine, ended: boolean): StringKey {
  if (ended) return engine === "waf" ? "rule_test.passed.ended.waf" : "rule_test.passed.ended.ids";
  return engine === "waf" ? "rule_test.passed.waf" : "rule_test.passed.ids";
}

type CountedMistake = NonNullable<RuleTestResult["mistake"]>;

function mistakePart(mistake: CountedMistake): string {
  if (!mistake.counted) return t("rule_test.mistake.repeated");
  if (mistake.left === 0) return t("rule_test.mistake.last", { count: MISTAKES_ALLOWED });
  return t("rule_test.mistake.counted", { count: MISTAKES_ALLOWED - mistake.left });
}

function failedBenignPart(result: RuleTestResult, engine: Engine): string[] {
  if (!result.failed_benign.length || (result.ok && result.summary)) return [];
  return [t(engine === "waf" ? "rule_test.failed_benign.waf" : "rule_test.failed_benign.ids", { count: result.failed_benign.length })];
}

function Passing({ result, engine, ended, mistake }: { result: RuleTestResult; engine: Engine; ended: boolean; mistake?: CountedMistake | null }) {
  if (result.passed) return <Notice tone="ok">{t(passedKey(engine, ended))}</Notice>;
  const denied = result.denied_customers ?? [];
  if (result.failed_benign.length || denied.length) {
    const parts = [
      ...failedBenignPart(result, engine),
      ...(denied.length ? [t("rule_test.denied_customers", { addresses: addressList(denied) })] : []),
      ...(mistake ? [mistakePart(mistake)] : []),
    ];
    if (!parts.length) return null;
    return <Notice tone="danger">{parts.join(t("rule_test.failed.and"))}</Notice>;
  }
  if (result.untested_benign.length) return <Notice tone="danger">{t("rule_test.untested_benign", { cases: benignTitles(result, result.untested_benign) })}</Notice>;
  if (result.ok) return <Notice tone="danger">{t(engine === "waf" ? "rule_test.no_benign.waf" : "rule_test.no_benign.ids")}</Notice>;
  return <Notice tone="danger">{t("rule_test.failed_engine")}</Notice>;
}

function MistakeApart({ result }: { result: RuleTestResult }) {
  const mistake = result.mistake;
  if (!mistake || result.failed_benign.length || (result.denied_customers ?? []).length) return null;
  return <Notice tone={mistake.counted ? "danger" : "warn"}>{mistakePart(mistake)}</Notice>;
}

export const MISTAKES_ALLOWED = 3;


interface Outcomes {
  count: number;
  refused: number;
  denied: number;
  passed: number;
}

function OutcomeLine({ section, tally, passedKey }: { section: StringKey; tally: Outcomes; passedKey: StringKey }) {
  return (
    <Stats>
      <Stat label={t(section)} value={t("r30.rule_test.count.denied_value", { count: count(tally.count) })} />
      <Stat label={t("rule_test.refused")} value={count(tally.refused)} />
      <Stat label={t("r30.rule_test.deny")} value={count(tally.denied)} />
      <Stat label={t(passedKey)} value={count(tally.passed)} />
    </Stats>
  );
}

type CaseSections = Pick<NonNullable<RuleTestResult["summary"]>, "attack_cases" | "tool_cases" | "probe_cases" | "benign_cases">;

function sectionOf(summary: CaseSections, kind: CaseKind): Outcomes & { alerted: number } {
  return summary[`${kind}_cases`];
}

function ToolRunsLine({ runs, engine }: { runs: NonNullable<NonNullable<RuleTestResult["summary"]>["tool_runs"]>; engine: Engine }) {
  if (!runs.count) return null;
  return (
    <Stats>
      <Stat label={t("r42.rule_test.section.tool_runs")} value={t("r42.rule_test.run_count", { count: count(runs.count) })} />
      {engine === "waf" && <Stat label={t("r30.rule_test.deny")} value={count(runs.denied)} />}
      <Stat label={t("rule_test.untested")} value={count(runs.untested)} />
    </Stats>
  );
}

function UnreplayedLine({ untested }: { untested: number }) {
  return (
    <Stats>
      <Stat label={t("r40.rule_test.section.attacker")} value={t("r56.rule_test.request_count", { count: count(untested) })} />
      <Stat label={t("rule_test.untested")} value={count(untested)} />
    </Stats>
  );
}

export function UnreplayedRequests({ result, engine }: { result: RuleTestResult; engine: Engine }) {
  if (engine !== "ids" || !(result.summary?.attacker_requests.untested ?? 0)) return null;
  return (
    <PaneSection title={t("r40.rule_test.section.attacker")}>
      <Text>{t("r56.rule_test.untested_requests.ids")}</Text>
    </PaneSection>
  );
}

export function CaughtCounts({ result, engine }: { result: RuleTestResult; engine: Engine }) {
  const summary = result.summary;
  if (!summary) return null;
  const shown = CASE_KIND_ORDER.filter((kind) => kind === "benign" || sectionOf(summary, kind).count > 0);
  const sent = summary.attacker_requests;
  if (engine === "ids") {
    return (
      <Stack gap="sm">
        <Stats>
          {shown.map((kind) => {
            const section = sectionOf(summary, kind);
            return <Stat key={kind} label={t(CASE_KIND_ALERTED[kind])} value={`${count(section.alerted)}/${count(section.count)}`} />;
          })}
        </Stats>
        {(sent.untested ?? 0) > 0 && <UnreplayedLine untested={sent.untested ?? 0} />}
        {summary.tool_runs && <ToolRunsLine runs={summary.tool_runs} engine={engine} />}
      </Stack>
    );
  }
  return (
    <Stack gap="sm">
      {shown.map((kind) => (
        <OutcomeLine key={kind} section={CASE_KIND_WORD[kind]} tally={sectionOf(summary, kind)} passedKey={kind === "benign" ? "rule_test.let_through" : "rule_test.missed"} />
      ))}
      {sent.count > 0 && <OutcomeLine section="r40.rule_test.section.attacker" tally={sent} passedKey="rule_test.missed" />}
      {summary.tool_runs && <ToolRunsLine runs={summary.tool_runs} engine={engine} />}
    </Stack>
  );
}

function Verdict({ result, stale, engine, ended, staleShownAbove }: Required<Omit<RuleTestSectionProps, "result">> & { result: RuleTestResult }) {
  if (!stale || ended) return <Passing result={result} engine={engine} ended={ended} mistake={stale && !ended ? null : result.mistake} />;
  return staleShownAbove ? null : <Notice tone="warn">{t("rule_test.stale")}</Notice>;
}

export function RuleTestSection({ result, stale, engine, ended = false, staleShownAbove = false }: RuleTestSectionProps) {
  if (!result) return null;
  if (stale && staleShownAbove && !ended) return null;
  return (
    <PaneSection ruled title={t("rule_test.title")}>
      {result.ok && <CaughtCounts result={result} engine={engine} />}
      <Verdict result={result} stale={stale} engine={engine} ended={ended} staleShownAbove={staleShownAbove} />
      {result.after_end && <Notice tone="info">{t("rule_test.after_end")}</Notice>}
      {(!stale || ended) && <MistakeApart result={result} />}
      <AgainstApplied changes={result.against_applied} cases={result.cases} engine={engine} />
      <RuleTestTable cases={shownCases(result.cases)} />
      <AttackerRequestRows result={result} />
      <UnreplayedRequests result={result} engine={engine} />
      {result.untested_tools ? <UntestedTools tools={result.untested_tools} engine={engine} /> : <Untested untested={result.untested} />}
    </PaneSection>
  );
}

export interface BenchCalls {
  check: () => Promise<RuleCheck>;
  test: () => Promise<RuleTestResult>;
  apply: (tested: number | null) => Promise<AppliedNow>;
}

type BenchStep = "check" | "test" | "apply";

function asProblems(errors: Array<{ path: string; code: string; line?: number | null; message?: string; params?: Record<string, unknown> }>): RuleProblem[] {
  return errors.map((error) => ({
    path: error.path,
    code: error.code,
    line: error.line ?? null,
    message: error.message ?? (typeof error.params?.message === "string" ? error.params.message : undefined),
  }));
}

export function useRuleBench(body: string) {
  const [problems, setProblems] = useState<RuleProblem[]>([]);
  const [problemsFor, setProblemsFor] = useState<string | null>(null);
  const [passedFor, setPassedFor] = useState<string | null>(null);
  const [result, setResult] = useState<RuleTestResult | undefined>(undefined);
  const [testedBody, setTestedBody] = useState<string | null>(null);
  const [failure, setFailure] = useState<ApiError | undefined>(undefined);
  const [applied, setApplied] = useState<AppliedNow | undefined>(undefined);
  const [busy, setBusy] = useState<BenchStep | null>(null);
  const [running, setRunning] = useState(false);
  const [finished, setFinished] = useState(0);
  const [answered, setAnswered] = useState(0);
  const testedHere = useRef(false);
  const resultTakesTheAnswer = useRef(false);

  const showProblems = (found: RuleProblem[]) => {
    setProblems(found);
    setProblemsFor(found.length ? body : null);
  };

  const step = async <T,>(name: BenchStep, work: () => Promise<T>): Promise<T | undefined> => {
    setBusy(name);
    setFailure(undefined);
    setApplied(undefined);
    try {
      return await work();
    } catch (failed) {
      const error = failed instanceof ApiError ? failed : new ApiError(0, [{ path: "", code: "network" }]);
      const fieldProblems = asProblems(error.errors.filter((one) => !REQUEST_ONLY_PATHS.has(one.path)));
      showProblems(fieldProblems);
      if (fieldProblems.length < error.errors.length) setFailure(error);
      return undefined;
    } finally {
      setBusy(null);
      if (!resultTakesTheAnswer.current) setAnswered((was) => was + 1);
      resultTakesTheAnswer.current = false;
    }
  };

  const check = (calls: BenchCalls) => step("check", async () => {
    const said = await calls.check();
    showProblems(asProblems(said.errors));
    setPassedFor(said.ok ? body : null);
    return said;
  });

  const test = (calls: { test: () => Promise<RuleTestResult | null>; testedBody?: () => string }) => step("test", async () => {
    const said = await calls.test();
    if (said === null) return undefined;
    showProblems(asProblems(said.errors));
    testedHere.current = true;
    setResult(said);
    setTestedBody(calls.testedBody ? calls.testedBody() : body);
    setPassedFor(null);
    if (!said.errors.length) {
      resultTakesTheAnswer.current = true;
      setFinished((was) => was + 1);
    }
    return said;
  });

  const apply = (calls: BenchCalls) => step("apply", async () => {
    const said = await calls.apply(result?.test ?? null);
    showProblems([]);
    setApplied(said);
    return said;
  });

  const seed = useCallback((seeded: RuleTestResult, forBody: string | null, preferred = false) => {
    if (preferred && !testedHere.current) {
      setResult(seeded);
      setTestedBody(forBody);
      return;
    }
    setResult((was) => was ?? seeded);
    setTestedBody((was) => was ?? forBody);
  }, []);

  const forget = useCallback(() => {
    testedHere.current = false;
    setResult(undefined);
    setTestedBody(null);
    setApplied(undefined);
    setPassedFor(null);
  }, []);

  const finishedRunning = useCallback(() => setFinished((was) => was + 1), []);
  const dismissApplied = useCallback(() => setApplied(undefined), []);

  const shownProblems = problemsFor === body ? problems : [];
  return {
    problems: shownProblems,
    passed: passedFor === body && !shownProblems.length,
    result,
    shownResult: busy === "test" || running ? undefined : result,
    stale: result !== undefined && testedBody !== body,
    applicable: result !== undefined && result.passed && testedBody === body,
    verdict: result !== undefined && testedBody === body ? result.passed : null,
    inFlight: busy !== null || running,
    failure,
    applied,
    busy,
    running,
    finished,
    answered,
    setRunning,
    check,
    test,
    apply,
    seed,
    forget,
    dismissApplied,
    finishedRunning,
  };
}

export type RuleBench = ReturnType<typeof useRuleBench>;

export function useResultInView(finished: number) {
  const shown = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!finished) return;
    try {
      shown.current?.scrollIntoView?.({ block: "start", behavior: "smooth" });
    } catch {
      shown.current?.scrollIntoView?.();
    }
  }, [finished]);
  return shown;
}

export function useOutcomeInView(answered: number) {
  const shown = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!answered || !shown.current?.firstElementChild) return;
    try {
      shown.current.scrollIntoView?.({ block: "nearest", behavior: "smooth" });
    } catch {
      shown.current.scrollIntoView?.();
    }
  }, [answered]);
  return shown;
}

function rememberedKey(round: number, engine: Engine): string {
  return `cr.rule_test.${round}.${engine}`;
}

export function rememberTest(round: number, engine: Engine, content: string, test: number): void {
  try {
    localStorage.setItem(rememberedKey(round, engine), JSON.stringify({ content, test }));
  } catch {
    return;
  }
}

export function rememberedTest(round: number, engine: Engine, content: string): number | null {
  try {
    const held = JSON.parse(localStorage.getItem(rememberedKey(round, engine)) ?? "null") as { content?: unknown; test?: unknown } | null;
    return held && held.content === content && typeof held.test === "number" ? held.test : null;
  } catch {
    return null;
  }
}

function readTest(round: number, engine: Engine, test: number): Promise<RuleTestResult> {
  if (engine === "waf") return api.get("/api/rounds/{round_id}/defence/waf/tests/{test_id}/", { params: { round_id: round, test_id: test } });
  return api.get("/api/rounds/{round_id}/defence/ids/rules/tests/{test_id}/", { params: { round_id: round, test_id: test } });
}

export const RUNNING_TEST_READ_EVERY_MS = 5_000;

export interface LatestTestProps {
  round: number;
  engine: Engine;
  content: string | null;
  body: string;
  liveBody: string;
  head: { tested: number | null; same_as_tested: boolean } | undefined;
  recorded: boolean | undefined;
  bench: RuleBench;
  stored?: number | null;
}

export function useLatestTest({ round, engine, content, body, liveBody, head, recorded, bench, stored = null }: LatestTestProps): void {
  const remembered = content === null ? null : (stored ?? rememberedTest(round, engine, content));
  const headTest = head?.tested ?? null;
  const wanted = remembered ?? headTest;
  const { seed, setRunning, finishedRunning } = bench;
  const mistake = bench.result?.mistake;
  useEffect(() => {
    if (!mistake) return;
    if (mistake.counted) hearMistakesLeft(round, mistake.left);
    followNow(round);
  }, [mistake, round]);
  useEffect(() => {
    if (content === null || wanted === null) return undefined;
    const forBody = remembered !== null ? body : (head?.same_as_tested && recorded ? liveBody : null);
    let stopped = false;
    let waited = false;
    let again: ReturnType<typeof setTimeout> | undefined;
    const read = () => readTest(round, engine, wanted).then((said) => {
      if (stopped) return;
      setRunning(said.running);
      if (said.running) {
        waited = true;
        again = setTimeout(() => void read(), RUNNING_TEST_READ_EVERY_MS);
        return;
      }
      seed(said, forBody, remembered !== null);
      if (waited) finishedRunning();
    }).catch(() => setRunning(false));
    void read();
    return () => {
      stopped = true;
      clearTimeout(again);
      setRunning(false);
    };
  }, [round, engine, wanted, remembered !== null, content === null]);
}


export function useRoundPhase(round: number): { ended: boolean; running: boolean } {
  const { over, shown } = useRoundOver(round);
  return { ended: over, running: shown?.phase === "running" && !over };
}

const PROGRESS_LABEL = { test: "r20.rules.testing_elapsed", apply: "r21.rules.applying_elapsed" } as const;

export function TestProgress({ bench }: { bench: RuleBench }) {
  const doing = bench.busy === "test" || bench.running ? "test" : null;
  const since = useRef<{ doing: string; at: number } | null>(null);
  const [, setTick] = useState(0);
  if (doing && since.current?.doing !== doing) since.current = { doing, at: Date.now() };
  if (!doing) since.current = null;
  useEffect(() => {
    if (!doing) return undefined;
    const timer = setInterval(() => setTick((was) => was + 1), TEST_PROGRESS_TICK_MS);
    return () => clearInterval(timer);
  }, [doing]);
  if (!doing || since.current === null) return null;
  return <Text small>{t(PROGRESS_LABEL[doing], { seconds: Math.max(0, Math.round((Date.now() - since.current.at) / 1000)) })}</Text>;
}

let applyPresses = 0;

function nextApplyPress(): number {
  applyPresses += 1;
  return applyPresses;
}

export interface BenchState {
  running: boolean;
  inFlight: boolean;
  liveBeingRead: boolean;
  passed: boolean;
  differsFromLive: boolean;
}

export interface BenchDisabled {
  check: boolean;
  test: boolean;
  apply: boolean;
}

export function benchDisabled({ running, inFlight, liveBeingRead, passed, differsFromLive }: BenchState): BenchDisabled {
  const idle = !running || inFlight;
  return { check: idle, test: idle, apply: idle || liveBeingRead || !passed || !differsFromLive };
}

function ApplyButton({ bench, calls, disabled }: { bench: RuleBench; calls: BenchCalls; disabled: boolean }) {
  const applying = bench.busy === "apply";
  const press = useRef<string | null>(null);
  if (applying && press.current === null) press.current = `apply-${nextApplyPress()}`;
  if (!applying) press.current = null;
  const seconds = useElapsedSeconds(press.current);
  return (
    <Button small tone="dark" busy={applying} disabled={disabled} onClick={() => void bench.apply(calls)}>
      {applying ? t(PROGRESS_LABEL.apply, { seconds }) : t("rules.apply")}
    </Button>
  );
}

export function BenchButtons({ bench, calls, disabled }: { bench: RuleBench; calls: BenchCalls; disabled: BenchDisabled }) {
  return (
    <>
      <TestProgress bench={bench} />
      <Button small busy={bench.busy === "check"} disabled={disabled.check} onClick={() => void bench.check(calls)}>{t("rules.check")}</Button>
      <Button small tone="primary" busy={bench.busy === "test"} disabled={disabled.test} onClick={() => void bench.test(calls)}>{t("rules.test")}</Button>
      <ApplyButton bench={bench} calls={calls} disabled={disabled.apply} />
    </>
  );
}

export function BenchOutcome({ bench, onReload, problemsShownInline }: { bench: RuleBench; onReload: () => void; problemsShownInline?: (problem: RuleProblem) => boolean }) {
  const loose = problemsShownInline ? bench.problems.filter((problem) => !problemsShownInline(problem)) : bench.problems;
  const stale = bench.failure?.has("stale_version");
  const shown = useOutcomeInView(bench.answered);
  return (
    <div ref={shown} class="outcome-anchor">
      {bench.busy === "check" && <Notice tone="info">{t("rules.checking")}</Notice>}
      <RuleProblems problems={loose} />
      {bench.failure && (
        <ErrorNotice error={bench.failure}
          action={stale ? <Button small onClick={onReload}>{t("common.reload")}</Button> : undefined} />
      )}
      {bench.passed && !bench.applied && bench.busy === null && !bench.failure && <Notice tone="ok">{t("rules.check_ok")}</Notice>}
    </div>
  );
}
