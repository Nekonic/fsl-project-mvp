import { minutesSeconds } from "../../format";
import { ELAPSED_TICK_MS } from "../../elapsed";
import { useServerNow } from "../../api/serverClock";
import { errorText, t, tFor, type StringKey } from "../../strings";
import { Badge, Button, FieldNote, Stack, Table, Text, type Column } from "../../ui";
import {
  alertName, CHECK_GROUPS, checkFinding, checkGroupOf, checkLineName, type CheckAlert, type CheckGroup, type CheckLine, type WargameDocument,
} from "./wargameDocument";
import type { useWargameCheck } from "./wargameRange";

type Checking = ReturnType<typeof useWargameCheck>;

const FIRST_COLUMN: Record<CheckGroup, StringKey> = {
  prepare: "staff.wargame.check_col.line",
  benign_answered: "staff.wargame.check_col.request",
  attack_alerted: "staff.wargame.check_col.request",
  objective_lost: "staff.wargame.check_col.objective",
};

function CheckState({ checking }: { checking: Checking }) {
  const check = checking.check;
  const now = useServerNow(check?.state === "running", ELAPSED_TICK_MS);
  const runningFor = check?.started ? Math.max(0, Math.floor((now - Date.parse(check.started)) / 1000)) : 0;
  if (!check) return null;
  if (check.state === "running") return <Badge tone="warn">{t("staff.wargame.check_running", { elapsed: minutesSeconds(runningFor) })}</Badge>;
  return <>
    <Text strong>{t("staff.wargame.version", { number: check.version })}</Text>
    {check.check_state === "passed" && <Text strong tone="ok">{t("staff.wargame.check_result.passed")}</Text>}
    {check.check_state === "failed" && <Text strong tone="danger">{t("staff.wargame.check_result.failed")}</Text>}
  </>;
}

function Alerts({ alerts, signatures }: { alerts: CheckAlert[]; signatures: boolean }) {
  if (!alerts.length) return null;
  return (
    <ul class="check-alerts">
      {alerts.map((alert) => (
        <li key={`${alert.engine}:${alert.rule}:${alert.signature}`}>
          <span class="check-alert-name">{alertName(alert)}</span>
          {signatures && alert.signature && <code class="check-alert-signature">{alert.signature}</code>}
        </li>
      ))}
    </ul>
  );
}

function Finding({ line, document }: { line: CheckLine; document: WargameDocument }) {
  if (line.note === "raw") return line.passed ? null : <code class="check-raw">{line.detail}</code>;
  const found = checkFinding(line, document);
  return <>
    {found.text && <span>{found.text}</span>}
    <Alerts alerts={found.alerts} signatures={found.signatures} />
  </>;
}

function hasFinding(line: CheckLine, document: WargameDocument): boolean {
  if (line.note === "raw") return !line.passed && Boolean(line.detail);
  const found = checkFinding(line, document);
  return Boolean(found.text) || found.alerts.length > 0;
}

function GroupLines({ group, lines, document }: { group: CheckGroup; lines: CheckLine[]; document: WargameDocument }) {
  const failed = lines.filter((line) => !line.passed).length;
  const columns: Column<CheckLine>[] = [
    { key: "name", label: t(FIRST_COLUMN[group]), kind: "wrap", cell: (line) => checkLineName(line, document) },
    ...(failed ? [{ key: "passed", label: t("col.result"), kind: "nowrap" as const, cell: (line: CheckLine) => (line.passed ? null : <Text strong tone="danger">{t("mark.no")}</Text>) }] : []),
    ...(lines.some((line) => hasFinding(line, document)) ? [{ key: "found", label: t("staff.wargame.check_col.detail"), kind: "wrap" as const, cell: (line: CheckLine) => <Finding line={line} document={document} /> }] : []),
  ];
  return (
    <details class="check-group" open={failed > 0}>
      <summary>
        <span class="check-group-title">{tFor("staff.wargame.check_group", group)}</span>
        <Text strong tone={failed ? "danger" : undefined}>{t("staff.wargame.check_count", { passed: lines.length - failed, total: lines.length })}</Text>
      </summary>
      <Table columns={columns} rows={lines} rowKey={(line, index) => `${line.code}:${line.subject}:${index}`} variant="compact" />
    </details>
  );
}

export function CheckPanel({ wargameId, unsaved, document, checking }: { wargameId: string | null; unsaved: boolean; document: WargameDocument; checking: Checking }) {
  const lines = checking.check?.lines ?? [];
  const groups = CHECK_GROUPS.map((group) => ({ group, lines: lines.filter((line) => checkGroupOf(line) === group) })).filter((one) => one.lines.length > 0);
  return (
    <Stack gap="sm">
      <div class="entry-actions">
        <Button small busy={checking.busy} disabled={!wargameId || unsaved || checking.check?.state === "running"}
          onClick={() => void checking.start()}>{t("staff.wargame.check")}</Button>
        <CheckState checking={checking} />
      </div>
      {checking.error && <FieldNote>{errorText(checking.error)}</FieldNote>}
      {groups.length > 0 && (
        <div class="check-groups">
          {groups.map(({ group, lines: held }) => <GroupLines key={group} group={group} lines={held} document={document} />)}
        </div>
      )}
    </Stack>
  );
}
