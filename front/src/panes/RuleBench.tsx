import { useCallback, useEffect, useRef, useState } from "preact/hooks";
import { useElapsedSeconds } from "../elapsed";
import { api, ApiError, type Schemas } from "../api/client";
import { followNow } from "../api/follow";
import { useResource } from "../api/hooks";
import { caseLabel, count } from "../format";
import { t, tFor, type StringKey } from "../strings";
import { Badge, Badges, Button, Code, ErrorNotice, Notice, PaneSection, Parts, Stack, Stat, Stats, Table, Text, type BadgeTone, type Column } from "../ui";
import type { Engine } from "./RuleVersions";


export type ReplayedCase = Schemas["ReplayedCase"];
type CaseCount = Schemas["CaseCount"];
type AttackerRequests = Schemas["AttackerRequests"];
export type RuleTestResult = Omit<Schemas["RuleTestResult"], "cases" | "attack_cases" | "probe_cases"> & {
  cases: ReplayedCase[];
  attack_cases?: CaseCount;
  probe_cases?: CaseCount;
  attacker_requests?: AttackerRequests;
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

function ChangeBadge({ on, waf, malicious }: { on: boolean; waf: boolean; malicious: boolean }) {
  return <Badge tone="neutral">{t(caughtKey(waf, on, malicious))}</Badge>;
}

export type CaseKindKey = "case_kind.attack" | "case_kind.tool" | "r25.case_kind.probe" | "case_kind.benign";

const CASE_KIND_ORDER: CaseKindKey[] = ["case_kind.attack", "case_kind.tool", "r25.case_kind.probe", "case_kind.benign"];

export function caseKindOf(row: ReplayedCase): CaseKindKey {
  if (!row.malicious) return "case_kind.benign";
  if (row.recorded_run) return "case_kind.tool";
  return row.sent ? "case_kind.attack" : "r25.case_kind.probe";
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
          {group.count > 1 && <> <Text strong>{t("rule_test.alert_times", { count: group.count })}</Text></>}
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

export interface PassedRequest {
  method: string;
  host: string | null;
  path: string;
  count: number;
}

export interface AttackerRequestCounts {
  byRules: number;
  byDeny: number;
  passed: number;
  total: number;
  rows: PassedRequest[];
}

type AttackerRequestsSent = Partial<AttackerRequests> & Pick<AttackerRequests, "replayed" | "refused">;

export function attackerRequestCounts(result: Pick<RuleTestResult, "attacker_requests">): AttackerRequestCounts | null {
  const sent = result.attacker_requests as AttackerRequestsSent | undefined;
  if (!sent) return null;
  const byDeny = sent.origin_denied ?? 0;
  const passed = sent.passed ?? Math.max(0, sent.replayed - sent.refused);
  return { byRules: sent.refused, byDeny, passed, total: sent.count ?? sent.replayed + byDeny, rows: sent.passed_requests ?? [] };
}

export function PassedRequests({ result }: { result: Pick<RuleTestResult, "attacker_requests"> }) {
  const rows = attackerRequestCounts(result)?.rows ?? [];
  if (!rows.length) return null;
  const columns: Column<PassedRequest>[] = [
    { key: "request", label: t("r37.rule_test.passed_requests"), kind: "mono", cell: (row) => `${row.method} ${row.host ?? ""}${row.path}` },
    { key: "count", label: "", kind: "num", cell: (row) => t("r37.rule_test.passed_request_count", { count: count(row.count) }) },
  ];
  return <Table columns={columns} rows={rows} rowKey={(row) => `${row.method} ${row.host ?? ""}${row.path}`} />;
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
  head: CaseKindKey;
}

export type TestLine = ReplayedCase | KindHead;

function isHead(line: TestLine): line is KindHead {
  return "head" in line;
}

export function linesByKind(cases: ReplayedCase[]): TestLine[] {
  const lines: TestLine[] = [];
  for (const kind of CASE_KIND_ORDER) {
    const rows = cases.filter((row) => caseKindOf(row) === kind);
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
    cell: (line, at) => (isHead(line) ? (index === 0 ? <Text strong tone="heading">{t(line.head)}</Text> : null) : column.cell(line, at)),
    span: index === 0 ? (line) => (isHead(line) ? columns.length : 1) : undefined,
  }));
  return <Table columns={lined} rows={linesByKind(cases)} rowKey={(line) => (isHead(line) ? `head:${line.head}` : line.case)} variant="grid" />;
}

function AgainstApplied({ changes, cases, engine }: { changes: RuleTestResult["against_applied"]; cases: ReplayedCase[]; engine: Engine }) {
  const shown = new Set(shownCases(cases).map((row) => row.case));
  const listed = changes.filter((change) => shown.has(change.case));
  if (!listed.length) return null;
  const waf = engine === "waf";
  const benign = new Set(cases.filter((row) => !row.malicious).map((row) => row.case));
  return (
    <Stack gap="sm">
      {listed.map((change) => (
        <Notice key={change.case}>
          <Text>{t("rule_test.against_applied")}</Text>{" "}
          <Text tone="heading">{caseLabel(change)}</Text>{" "}
          <ChangeBadge on={change.was} waf={waf} malicious={!benign.has(change.case)} /> <Text>→</Text> <ChangeBadge on={change.now} waf={waf} malicious={!benign.has(change.case)} />
        </Notice>
      ))}
    </Stack>
  );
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

function ToolRunLines({ title, lines }: { title: string; lines: Array<{ tool: string; runs: number }> }) {
  if (!lines.length) return null;
  return (
    <PaneSection title={title}>
      <Stack gap="sm">
        {lines.map((one) => <Text key={one.tool}>{t("r26.rule_test.tool_runs", { tool: one.tool, runs: count(one.runs) })}</Text>)}
      </Stack>
    </PaneSection>
  );
}

export function UntestedTools({ tools }: { tools: ToolRunsShown[] }) {
  const denied = tools.map((one) => ({ tool: one.tool, runs: deniedRuns(one) })).filter((one) => one.runs > 0);
  const untested = tools.map((one) => ({ tool: one.tool, runs: one.runs - deniedRuns(one) })).filter((one) => one.runs > 0);
  return (
    <>
      <ToolRunLines title={t("r33.rule_test.denied_tools")} lines={denied} />
      <ToolRunLines title={t("rule_test.untested")} lines={untested} />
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

function Passing({ result, engine, ended }: { result: RuleTestResult; engine: Engine; ended: boolean }) {
  if (result.passed) return <Notice tone="ok">{t(passedKey(engine, ended))}</Notice>;
  const denied = result.denied_customers ?? [];
  if (result.failed_benign.length || denied.length) {
    return (
      <>
        {result.failed_benign.length > 0 && <Notice tone="danger">{t(engine === "waf" ? "rule_test.failed_benign.waf" : "rule_test.failed_benign.ids", { cases: benignTitles(result, result.failed_benign) })}</Notice>}
        {denied.length > 0 && <Notice tone="danger">{t("rule_test.denied_customers", { addresses: denied.join(", ") })}</Notice>}
      </>
    );
  }
  if (result.untested_benign.length) return <Notice tone="danger">{t("rule_test.untested_benign", { cases: benignTitles(result, result.untested_benign) })}</Notice>;
  if (result.ok) return <Notice tone="danger">{t(engine === "waf" ? "rule_test.no_benign.waf" : "rule_test.no_benign.ids")}</Notice>;
  return <Notice tone="danger">{t("rule_test.failed_engine")}</Notice>;
}

function MistakeCounted({ result }: { result: RuleTestResult }) {
  const mistake = result.mistake;
  if (!mistake) return null;
  if (!mistake.counted) return <Notice tone="warn">{t("rule_test.mistake.repeated", { left: mistake.left, allowed: MISTAKES_ALLOWED })}</Notice>;
  if (mistake.left === 0) return <Notice tone="danger">{t("rule_test.mistake.last")}</Notice>;
  return <Notice tone="danger">{t("rule_test.mistake.counted", { count: MISTAKES_ALLOWED - mistake.left, left: mistake.left, allowed: MISTAKES_ALLOWED })}</Notice>;
}

export const MISTAKES_ALLOWED = 3;


function countOf(rows: ReplayedCase[]): CaseCount {
  const refused = rows.filter((row) => !deniedRow(row) && row.refused === true).length;
  const denied = rows.filter(deniedRow).length;
  return { count: rows.length, refused, alerted: rows.filter((row) => row.alerted).length, denied, passed: rows.length - refused - denied };
}

export function attackCounts(result: RuleTestResult): { attacks: CaseCount; probes: CaseCount } {
  const malicious = result.cases.filter((row) => row.malicious);
  return {
    attacks: result.attack_cases ?? countOf(malicious.filter((row) => row.sent)),
    probes: result.probe_cases ?? countOf(malicious.filter((row) => !row.sent)),
  };
}

export function CaughtCounts({ result, engine }: { result: RuleTestResult; engine: Engine }) {
  const waf = engine === "waf";
  const { attacks, probes } = attackCounts(result);
  const benign = result.cases.filter((row) => !row.malicious);
  const sent = attackerRequestCounts(result);
  const malicious = result.cases.filter((row) => row.malicious);
  const refusedByRules = (row: ReplayedCase) => !deniedRow(row) && row.refused === true;
  const counted = (given: CaseCount | undefined, sentRows: boolean) => given?.refused ?? malicious.filter((row) => Boolean(row.sent) === sentRows && refusedByRules(row)).length;
  const caughtOf = (tally: CaseCount, sentRows: boolean) => (waf ? counted(sentRows ? result.attack_cases : result.probe_cases, sentRows) : tally.alerted);
  return (
    <Stats>
      {attacks.count > 0 && <Stat label={t(waf ? "rule_test.count.attack_refused" : "rule_test.count.attack_alerted")} value={`${caughtOf(attacks, true)}/${attacks.count}`} />}
      {probes.count > 0 && malicious.some((row) => !row.sent) && <Stat label={t(waf ? "r26.rule_test.count.probe_refused" : "r26.rule_test.count.probe_alerted")} value={`${caughtOf(probes, false)}/${probes.count}`} />}
      <Stat label={t(waf ? "rule_test.count.benign_refused" : "rule_test.count.benign_alerted")} value={`${benign.filter(caught).length}/${benign.length}`} />
      {waf && sent && sent.total > 0 && (
        <>
          <Stat label={t("rule_test.count.attacker_refused")} value={t("r30.rule_test.count.denied_value", { count: count(sent.byRules) })} />
          <Stat label={t("r37.rule_test.count.attacker_denied")} value={t("r30.rule_test.count.denied_value", { count: count(sent.byDeny) })} />
          <Stat label={t("r37.rule_test.count.attacker_passed")} value={t("r30.rule_test.count.denied_value", { count: count(sent.passed) })} />
        </>
      )}
    </Stats>
  );
}

function Verdict({ result, stale, engine, ended, staleShownAbove }: Required<Omit<RuleTestSectionProps, "result">> & { result: RuleTestResult }) {
  if (!stale || ended) return <Passing result={result} engine={engine} ended={ended} />;
  return staleShownAbove ? null : <Notice tone="warn">{t("rule_test.stale")}</Notice>;
}

export function RuleTestSection({ result, stale, engine, ended = false, staleShownAbove = false }: RuleTestSectionProps) {
  if (!result) return null;
  if (stale && staleShownAbove && !ended) return null;
  return (
    <PaneSection ruled title={t("rule_test.title")}
      meta={result.ok ? <CaughtCounts result={result} engine={engine} /> : undefined}>
      <Verdict result={result} stale={stale} engine={engine} ended={ended} staleShownAbove={staleShownAbove} />
      {result.after_end && <Notice tone="info">{t("rule_test.after_end")}</Notice>}
      {!stale && <MistakeCounted result={result} />}
      <AgainstApplied changes={result.against_applied} cases={result.cases} engine={engine} />
      <RuleTestTable cases={shownCases(result.cases)} />
      <PassedRequests result={result} />
      {result.untested_tools ? <UntestedTools tools={result.untested_tools} /> : <Untested untested={result.untested} />}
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
  const [appliedWithTest, setAppliedWithTest] = useState(false);
  const [busy, setBusy] = useState<BenchStep | null>(null);
  const [running, setRunning] = useState(false);
  const [finished, setFinished] = useState(0);
  const testedHere = useRef(false);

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
    }
  };

  const check = (calls: BenchCalls) => step("check", async () => {
    const said = await calls.check();
    showProblems(asProblems(said.errors));
    setPassedFor(said.ok ? body : null);
    return said;
  });

  const test = (calls: Pick<BenchCalls, "test">) => step("test", async () => {
    const said = await calls.test();
    showProblems(asProblems(said.errors));
    testedHere.current = true;
    setResult(said);
    setTestedBody(body);
    setPassedFor(null);
    setFinished((was) => was + 1);
    return said;
  });

  const apply = (calls: BenchCalls) => step("apply", async () => {
    const said = await calls.apply(result?.test ?? null);
    showProblems([]);
    setAppliedWithTest(result !== undefined);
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
    failure,
    applied,
    appliedWithTest,
    busy,
    running,
    finished,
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
    if (mistake) followNow(round);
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

function noteText(key: StringKey | null): string | null {
  return key === null ? null : t(key);
}

export function appliedNote(applied: { same_as_tested: boolean }, withTest: boolean): StringKey | null {
  return withTest && !applied.same_as_tested ? "versions.not_same_as_tested" : null;
}

const ENDING_EVENTS = ["round.ended"];

export function useRoundEnded(round: number): boolean {
  const state = useResource("/api/rounds/{round_id}/defence/state/", { params: { round_id: round } }, { refreshOn: { round, kinds: ENDING_EVENTS } });
  const endsAt = state.data?.phase === "running" ? state.data.ends_at : null;
  const [pastEnd, setPastEnd] = useState(false);
  useEffect(() => {
    const wait = endsAt ? Date.parse(endsAt) - Date.now() : Number.NaN;
    setPastEnd(wait <= 0);
    if (!(wait > 0)) return undefined;
    const timer = setTimeout(() => setPastEnd(true), wait);
    return () => clearTimeout(timer);
  }, [endsAt]);
  return state.data?.phase === "ended" || (endsAt !== null && endsAt !== undefined && pastEnd);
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

function ApplyButton({ bench, calls, disabled }: { bench: RuleBench; calls: BenchCalls; disabled?: boolean }) {
  const applying = bench.busy === "apply";
  const press = useRef<string | null>(null);
  if (applying && press.current === null) press.current = `apply-${nextApplyPress()}`;
  if (!applying) press.current = null;
  const seconds = useElapsedSeconds(press.current);
  return (
    <Button small tone="dark" busy={applying} disabled={disabled || bench.busy !== null || bench.running || !bench.applicable} onClick={() => void bench.apply(calls)}>
      {applying ? t(PROGRESS_LABEL.apply, { seconds }) : t("rules.apply")}
    </Button>
  );
}

export function BenchButtons({ bench, calls, disabled }: { bench: RuleBench; calls: BenchCalls; disabled?: boolean }) {
  return (
    <>
      <TestProgress bench={bench} />
      <Button small busy={bench.busy === "check"} disabled={disabled || bench.busy !== null} onClick={() => void bench.check(calls)}>{t("rules.check")}</Button>
      <Button small tone="primary" busy={bench.busy === "test"} disabled={disabled || bench.busy !== null || bench.running} onClick={() => void bench.test(calls)}>{t("rules.test")}</Button>
      <ApplyButton bench={bench} calls={calls} disabled={disabled} />
    </>
  );
}

export function BenchOutcome({ bench, onReload, problemsShownInline, ended = false, engine = "waf" }: { bench: RuleBench; onReload: () => void; problemsShownInline?: (problem: RuleProblem) => boolean; ended?: boolean; engine?: Engine }) {
  const loose = problemsShownInline ? bench.problems.filter((problem) => !problemsShownInline(problem)) : bench.problems;
  const stale = bench.failure?.has("stale_version");
  return (
    <>
      {bench.busy === "check" && <Notice tone="info">{t("rules.checking")}</Notice>}
      <RuleProblems problems={loose} />
      {bench.failure && (
        <ErrorNotice error={bench.failure}
          action={stale ? <Button small onClick={onReload}>{t("common.reload")}</Button> : undefined} />
      )}
      {bench.passed && !bench.applied && bench.busy === null && !bench.failure && <Notice tone="ok">{t("rules.check_ok")}</Notice>}
      {bench.applied && !ended && (
        <Notice tone="ok" title={t("rules.applied_now", { version: bench.applied.version })}>
          {noteText(appliedNote(bench.applied, bench.appliedWithTest))}
        </Notice>
      )}
    </>
  );
}
