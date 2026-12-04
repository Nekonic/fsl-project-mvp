import { useState } from "preact/hooks";
import { api, RULE_TEST_TIMEOUT_MS } from "../api/client";
import { useResource } from "../api/hooks";
import { usePaneShownAgain } from "../router";
import { t, type StringKey } from "../strings";
import { Button, Code, ErrorNotice, Loading, Notice, Pane, PaneSection, Text } from "../ui";
import { useRereadUntilRecorded, useRuleVersions } from "./RuleVersions";
import { BenchOutcome, benchDisabled, RuleTestSection, TestProgress, useLatestTest, useResultInView, useRoundPhase, useRuleBench } from "./RuleBench";
import type { PaneProps } from "./types";

const RULE_EVENTS = ["rule.applied", "rule.refused", "round.ended"];

export function notRunningKey(bench: { result: { passed: boolean } | undefined; stale: boolean; applicable: boolean }): StringKey {
  if (bench.applicable) return "ids.not_running";
  if (bench.result && !bench.stale && !bench.result.passed) return "ids.not_running.failed";
  return "ids.not_running.untested";
}

export function IdsRules({ round }: PaneProps) {
  const rules = useResource("/api/rounds/{round_id}/defence/ids/rules/", { params: { round_id: round } }, { refreshOn: { round, kinds: RULE_EVENTS } });
  const versions = useRuleVersions(round, "ids");
  const live = rules.data?.text ?? "";
  const bench = useRuleBench(live);
  const resultShown = useResultInView(bench.shownResult ? bench.finished : 0);
  useLatestTest({ round, engine: "ids", content: rules.data ? live : null, body: live, liveBody: live, head: versions.head, recorded: rules.data?.recorded, bench, stored: rules.data?.tested ?? null });

  const { ended, running } = useRoundPhase(round);
  const [reread, setReread] = useState(false);
  const { dismissApplied } = bench;
  usePaneShownAgain("ids_rules", () => {
    dismissApplied();
    rules.reload();
  });
  useRereadUntilRecorded(round, "ids", rules.data?.recorded, ended, rules.reload, bench.inFlight);

  const test = async () => {
    setReread(false);
    const now = await api.get("/api/rounds/{round_id}/defence/ids/rules/", { params: { round_id: round } }).catch(() => undefined);
    if (!now && !rules.data) return;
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

  return (
    <Pane title={t("pane.ids_rules")}
      actions={!ended && <><TestProgress bench={bench} /><Button small tone="primary" busy={bench.busy === "test"} disabled={benchDisabled({ running, inFlight: bench.inFlight, liveBeingRead: false, passed: false, differsFromLive: false }).test} onClick={() => void test()}>{t("rules.test")}</Button></>}>
      {rules.error && <ErrorNotice error={rules.error} />}
      <BenchOutcome bench={bench} onReload={rules.reload} ended={ended} engine="ids" />
      {!rules.data ? (rules.error ? null : <Loading>{t("common.loading")}</Loading>) : (
        <PaneSection>
          {reread && <Notice tone="info">{t("ids.reread")}</Notice>}
          {!rules.data.recorded && running && <Notice tone="warn">{t(notRunningKey(bench))}</Notice>}
          <Text mono small>{rules.data.path}</Text>
          <Code wrap>{live}</Code>
        </PaneSection>
      )}
      <div ref={resultShown} class="result-anchor">
        <RuleTestSection result={bench.shownResult} stale={bench.stale} staleShownAbove={Boolean(rules.data && !rules.data.recorded && running)} engine="ids" ended={ended} />
      </div>
    </Pane>
  );
}
