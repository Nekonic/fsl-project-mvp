import { useState } from "preact/hooks";
import { api, RULE_TEST_TIMEOUT_MS } from "../api/client";
import { useResource } from "../api/hooks";
import { clock } from "../format";
import { usePaneShownAgain } from "../router";
import { t, tFor, type StringKey } from "../strings";
import { Badge, Button, Code, ErrorNotice, Fold, Loading, Notice, Pane, PaneSection, Table, Text, type Column } from "../ui";
import { AppliedMeta, VersionNote, useRereadUntilRecorded, useRuleVersions, type AppliedVersion } from "./RuleVersions";
import { BenchOutcome, RuleTestSection, useLatestTest, useResultInView, useRoundEnded, useRuleBench } from "./RuleBench";
import type { PaneProps } from "./types";

const RULE_EVENTS = ["rule.applied", "rule.refused", "round.ended"];

function StoredVersion({ round, version }: { round: number; version: number }) {
  const shown = useResource("/api/rounds/{round_id}/defence/ids/rules/versions/{version}/", { params: { round_id: round, version } });
  if (shown.error) return <ErrorNotice error={shown.error} />;
  if (!shown.data) return <Loading>{t("common.loading")}</Loading>;
  return (
    <PaneSection title={t("waf.version.title", { version })} meta={<Text mono small>{shown.data.sha.slice(0, 12)}</Text>}>
      <Code>{shown.data.files[0]?.text || t("waf.file.empty")}</Code>
    </PaneSection>
  );
}

export function notRunningKey(bench: { result: { passed: boolean } | undefined; stale: boolean; applicable: boolean }): StringKey {
  if (bench.applicable) return "ids.not_running";
  if (bench.result && !bench.stale && !bench.result.passed) return "ids.not_running.failed";
  return "ids.not_running.untested";
}

export function IdsRules({ round }: PaneProps) {
  const rules = useResource("/api/rounds/{round_id}/defence/ids/rules/", { params: { round_id: round } }, { refreshOn: { round, kinds: RULE_EVENTS } });
  const versions = useRuleVersions(round, "ids");
  const [opened, setOpened] = useState<number | null>(null);
  const live = rules.data?.text ?? "";
  const bench = useRuleBench(live);
  const resultShown = useResultInView(bench.finished);
  useLatestTest({ round, engine: "ids", content: rules.data ? live : null, body: live, liveBody: live, head: versions.head, recorded: rules.data?.recorded, bench, stored: rules.data?.tested ?? null });

  const ended = useRoundEnded(round);
  const [reread, setReread] = useState(false);
  usePaneShownAgain("ids_rules", rules.reload);
  useRereadUntilRecorded(round, "ids", rules.data?.recorded, ended, rules.reload);

  const test = async () => {
    setReread(false);
    const now = await api.get("/api/rounds/{round_id}/defence/ids/rules/", { params: { round_id: round } }).catch(() => undefined);
    if (now && now.text !== live) {
      rules.setData(now);
      setReread(true);
      return;
    }
    await bench.test({
      test: async () => {
        return api.post("/api/rounds/{round_id}/defence/ids/rules/test/", { params: { round_id: round }, body: { text: live }, timeoutMs: RULE_TEST_TIMEOUT_MS });
      },
    });
  };

  const versionColumns: Column<AppliedVersion>[] = [
    { key: "version", label: t("versions.col.version"), kind: "num", cell: (row) => row.version },
    { key: "at", label: t("versions.col.applied_at"), kind: "mono", cell: (row) => clock(row.applied_at) },
    { key: "source", label: t("versions.col.source"), cell: (row) => <Badge>{tFor("versions.source", row.source)}</Badge> },
    { key: "sha", label: t("versions.col.sha"), kind: "mono", cell: (row) => row.sha.slice(0, 12) },
    { key: "note", label: t("versions.col.tested"), cell: (row) => <VersionNote version={row} /> },
    { key: "open", label: "", kind: "end", cell: (row) => <Button small onClick={() => setOpened(opened === row.version ? null : row.version)}>{t(opened === row.version ? "waf.version.close" : "waf.version.open")}</Button> },
  ];

  return (
    <Pane title={t("pane.ids_rules")} meta={<AppliedMeta head={versions.head} loading={versions.loading} />}
      actions={<Button small tone="primary" busy={bench.busy === "test"} disabled={ended || !rules.data || bench.busy !== null || bench.running} onClick={() => void test()}>{t("rules.test")}</Button>}>
      {ended && <Notice tone="info">{t("rules.round_ended")}</Notice>}
      {rules.error && <ErrorNotice error={rules.error} />}
      <BenchOutcome bench={bench} onReload={rules.reload} ended={ended} />
      {!rules.data ? (rules.error ? null : <Loading>{t("common.loading")}</Loading>) : (
        <PaneSection>
          {reread && <Notice tone="info">{t("ids.reread")}</Notice>}
          {!rules.data.recorded && !ended && <Notice tone="warn">{t(notRunningKey(bench))}</Notice>}
          <Text mono small tone="muted">{rules.data.path}</Text>
          <Code>{live || t("waf.file.empty")}</Code>
          {!ended && <Text tone="muted" small>{t("ids.terminal_note")}</Text>}
          {!ended && <Fold lines={[t("ids.terminal_note.check"), t("ids.terminal_note.untested"), t("ids.terminal_note.logging"), t("ids.terminal_note.eve")]} />}
        </PaneSection>
      )}
      <div ref={resultShown} class="result-anchor">
        <RuleTestSection result={bench.result} stale={bench.stale} untestedText={t("rule_test.not_yet.ids")} engine="ids" ended={ended} />
      </div>
      <PaneSection title={t("versions.title")} ruled>
        {versions.error ? <ErrorNotice error={versions.error} />
          : <Table columns={versionColumns} rows={[...versions.versions].reverse()} rowKey={(row) => row.version} variant="grid" empty={t("versions.none")} />}
      </PaneSection>
      {opened !== null && <StoredVersion round={round} version={opened} />}
    </Pane>
  );
}
