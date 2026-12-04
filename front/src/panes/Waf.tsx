import { useEffect, useRef, useState } from "preact/hooks";
import { api, RULE_TEST_TIMEOUT_MS, type Schemas } from "../api/client";
import { useEvents, useResource } from "../api/hooks";
import { usePaneShownAgain } from "../router";
import { t } from "../strings";
import { Badge, Banner, CodeEditor, ErrorNotice, Loading, Notice, Pane, PaneSection, Row, Select, Text } from "../ui";
import { showAnsweredVersion, useRereadUntilRecorded, useRuleVersions } from "./RuleVersions";
import { BenchButtons, BenchOutcome, benchDisabled, RuleTestSection, fileName, rememberTest, useLatestTest, useResultInView, useRoundPhase, useRuleBench, type BenchCalls } from "./RuleBench";
import type { PaneProps } from "./types";

type WafFile = Schemas["WafFile"];
type WafRead = Schemas["WafRead"];

const BELOW_FLOOR = "limit.below_floor";
const SHARED_KEY = "limit.shared_key";

export function inFileOrder(files: WafFile[]): WafFile[] {
  return [...files].sort((one, other) => one.path.localeCompare(other.path));
}

function asMap(files: WafFile[]): Record<string, string> {
  return Object.fromEntries(files.map((one) => [one.path, one.text]));
}

function contentOf(files: Record<string, string>): string {
  return JSON.stringify(Object.entries(files).sort(([one], [other]) => one.localeCompare(other)));
}

function changedOf(draft: Record<string, string>, live: Record<string, string>): Record<string, string> {
  return Object.fromEntries(Object.entries(draft).filter(([path, text]) => live[path] !== text));
}

function draftKey(round: number): string {
  return `cr.waf_draft.${round}`;
}

export function keepDraft(round: number, base: number, changed: Record<string, string>): void {
  try {
    if (Object.keys(changed).length) localStorage.setItem(draftKey(round), JSON.stringify({ base, files: changed }));
    else localStorage.removeItem(draftKey(round));
  } catch {
    return;
  }
}

export function keptDraft(round: number, base: number, live: Record<string, string>): Record<string, string> {
  try {
    const held = JSON.parse(localStorage.getItem(draftKey(round)) ?? "null") as { base?: unknown; files?: unknown } | null;
    if (!held || held.base !== base || typeof held.files !== "object" || held.files === null) return live;
    const files = Object.entries(held.files as Record<string, unknown>)
      .filter((entry): entry is [string, string] => entry[0] in live && typeof entry[1] === "string");
    return { ...live, ...Object.fromEntries(files) };
  } catch {
    return live;
  }
}

const SITE_FILE = /^([a-z0-9-]+(?:\.[a-z0-9-]+)+)\.conf$/;

export function includedWhere(path: string): string | null {
  const name = fileName(path);
  if (!path.startsWith("/etc/nginx/")) return null;
  if (name === "http.conf") return t("waf.file.http_block");
  const site = SITE_FILE.exec(name);
  return site ? t("waf.file.server_block", { host: site[1] }) : null;
}

export function Waf({ round }: PaneProps) {
  const read = useResource("/api/rounds/{round_id}/defence/waf/", { params: { round_id: round } }, { refreshOn: { round, kinds: ["rule.applied", "rule.refused"] } });
  const versions = useRuleVersions(round, "waf");
  const [draft, setDraft] = useState<Record<string, string> | null>(null);
  const [path, setPath] = useState<string>("");
  const [base, setBase] = useState(0);
  const [appliedOver, setAppliedOver] = useState<{ read: WafRead; content: string } | null>(null);
  const live = read.data ? asMap(read.data.files) : {};
  const { ended, running } = useRoundPhase(round);
  const rereading = appliedOver !== null && !read.error && (read.data === appliedOver.read || read.loading);
  const shownFiles = ended ? live : draft;
  const changed = draft && !ended && !rereading ? changedOf(draft, live) : {};
  const body = JSON.stringify(changed);
  const bench = useRuleBench(body);
  const resultShown = useResultInView(bench.shownResult ? bench.finished : 0);

  useEffect(() => {
    if (appliedOver !== null && !rereading) setAppliedOver(null);
  }, [appliedOver, rereading]);

  const [awaitedLive, setAwaitedLive] = useState<number | null>(null);
  const liveRead = read.data;
  useEffect(() => {
    if (awaitedLive === null) return;
    if (ended || (liveRead?.recorded && liveRead.version >= awaitedLive)) setAwaitedLive(null);
  }, [awaitedLive, liveRead, ended]);

  const liveSeen = useRef<string | null>(null);
  const { forget } = bench;
  useEffect(() => {
    if (!read.data) return;
    const liveNow = JSON.stringify([read.data.version, read.data.recorded, contentOf(asMap(read.data.files))]);
    if (liveSeen.current !== null && liveSeen.current !== liveNow && appliedOver === null) forget();
    liveSeen.current = liveNow;
    setDraft(keptDraft(round, read.data.version, asMap(read.data.files)));
    setBase(read.data.version);
    setPath((was) => was || inFileOrder(read.data?.files ?? [])[0]?.path || "");
  }, [read.data]);

  const { dismissApplied } = bench;
  usePaneShownAgain("waf", () => {
    dismissApplied();
    read.reload();
  });
  const appliedVersion = bench.applied?.version;
  const newestVersion = Math.max(read.data?.version ?? 0, versions.head?.version ?? 0);
  useEffect(() => {
    if (appliedVersion !== undefined && newestVersion > appliedVersion) dismissApplied();
  }, [appliedVersion, newestVersion, dismissApplied]);
  const { reload } = read;
  useRereadUntilRecorded(round, "waf", read.data?.recorded, ended, reload, bench.inFlight);
  useRereadUntilChecked(read.data, ended, reload);
  const appliedRead = useResource("/api/rounds/{round_id}/defence/waf/versions/{version}/",
    read.data && !read.data.recorded && read.data.version > 0 && !ended ? { params: { round_id: round, version: read.data.version } } : null);
  const outside = running && !rereading ? filesOutsideApplied(read.data, appliedRead.data) : null;
  const content = draft === null ? null : contentOf(draft);
  const edited = Object.keys(changed).length > 0;
  const liveContent = appliedOver?.content ?? (read.data?.recorded ? contentOf(live) : null);
  const disabled = benchDisabled({
    running,
    inFlight: bench.inFlight,
    liveBeingRead: rereading || awaitedLive !== null,
    passed: bench.verdict ?? (!edited && read.data?.tested != null),
    differsFromLive: content !== null && content !== liveContent,
  });
  useLatestTest({ round, engine: "waf", content, body, liveBody: JSON.stringify({}), head: versions.head, recorded: read.data?.recorded, bench });

  const calls: BenchCalls = {
    check: () => api.post("/api/rounds/{round_id}/defence/waf/check/", { params: { round_id: round }, body: { files: changed } }),
    test: async () => {
      const said = await api.post("/api/rounds/{round_id}/defence/waf/test/", { params: { round_id: round }, body: { files: changed }, timeoutMs: RULE_TEST_TIMEOUT_MS });
      if (said.ok && content !== null) rememberTest(round, "waf", content, said.test);
      return said;
    },
    apply: async (tested) => {
      const said = await api.post("/api/rounds/{round_id}/defence/waf/apply/", { params: { round_id: round }, body: { files: changed, base_version: base, tested } });
      keepDraft(round, said.version, {});
      if (read.data && content !== null) setAppliedOver({ read: read.data, content });
      setAwaitedLive(said.version);
      setBase(said.version);
      showAnsweredVersion(round, "waf", { ...said, tested, source: "console" });
      read.reload();
      return said;
    },
  };

  const badLines = new Set(bench.problems.filter((problem) => problem.path === path).map((problem) => problem.line)
    .filter((line): line is number => typeof line === "number"));
  const fileOptions = inFileOrder(read.data?.files ?? []).map((one) => ({
    value: one.path,
    label: changed[one.path] !== undefined ? `${fileName(one.path)} *` : fileName(one.path),
  }));

  return (
    <Pane title={t("pane.waf")}
      actions={!ended && <BenchButtons bench={bench} calls={calls} disabled={disabled} />}>
      {read.error && <ErrorNotice error={read.error} />}
      <BenchOutcome bench={bench} onReload={read.reload} />
      {draft === null || shownFiles === null ? (read.error ? null : <Loading>{t("common.loading")}</Loading>) : (
        <PaneSection>
          {outside && <Notice tone="warn">{outside.length ? t("r31.waf.changed_files", { files: outside.join(", ") }) : t("waf.not_running")}</Notice>}
          <Select mono value={path} options={fileOptions} label={t("waf.file")} onValue={setPath} />
          <Row><Text small mono>{path}</Text>{changed[path] !== undefined && <Badge tone="info">{t("waf.file.edited")}</Badge>}</Row>
          {includedWhere(path) && <Text small>{includedWhere(path)}</Text>}
          <CodeEditor minLines={12} value={shownFiles[path] ?? ""} badLines={badLines} label={fileName(path)} readOnly={ended || rereading}
            onValue={(text) => {
              if (ended || rereading) return;
              const edited = { ...draft, [path]: text };
              setDraft(edited);
              keepDraft(round, base, changedOf(edited, live));
            }} />
        </PaneSection>
      )}
      <div ref={resultShown} class="result-anchor">
        <RuleTestSection result={bench.shownResult} stale={bench.stale && !bench.applied} staleShownAbove={outside !== null} engine="waf" ended={ended} />
      </div>
    </Pane>
  );
}

export function filesOutsideApplied(live: WafRead | undefined, applied: { version: number; files: WafFile[] } | undefined): string[] | null {
  if (!live || live.recorded || !applied || applied.version !== live.version) return null;
  return changedFiles(live.files, applied.files);
}

export function changedFiles(live: WafFile[], applied: WafFile[] | undefined): string[] {
  if (!applied) return [];
  const was = new Map(applied.map((one) => [one.path, one.text]));
  return live.filter((one) => was.get(one.path) !== one.text).map((one) => fileName(one.path));
}

export const UNCHECKED_REREAD_MS = 1_000;

export function useRereadUntilChecked(read: { checked?: boolean } | undefined, ended: boolean, reread: () => void): void {
  useEffect(() => {
    if (read?.checked !== false || ended) return undefined;
    const timer = setTimeout(reread, UNCHECKED_REREAD_MS);
    return () => clearTimeout(timer);
  }, [read, ended, reread]);
}

export function LimitWarningBanner({ round }: { round: number }) {
  const [warned, setWarned] = useState<{ kind: string; zone: string; rate: number; floor: number } | null>(null);
  useEvents(round, [BELOW_FLOOR, SHARED_KEY], (events) => {
    const last = events[events.length - 1];
    if (!last?.body) return;
    const body = last.body;
    setWarned({ kind: last.kind, zone: String(body.zone ?? ""), rate: Number(body.rate_rpm ?? 0), floor: Number(body.floor_rpm ?? 0) });
  }, true);
  if (!warned) return null;
  if (warned.kind === SHARED_KEY) return <Banner title={t("waf.limit.shared_key")} detail={t("waf.limit.shared_key.detail", warned)} />;
  return <Banner title={t("waf.limit.below_floor")} detail={t("waf.limit.below_floor.detail", warned)} />;
}
