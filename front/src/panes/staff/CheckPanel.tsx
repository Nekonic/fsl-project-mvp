import { errorText, t, tFor } from "../../strings";
import { Badge, Button, FieldNote, Stack, Table, Text, type Column } from "../../ui";
import {
  alertName, CHECK_GROUPS, checkFinding, checkStateWord, checkGroupOf, checkLineName, type CheckAlert, type CheckGroup, type CheckLine, type WargameDocument,
} from "./wargameDocument";
import { useCheckElapsed, type useWargameCheck } from "./wargameRange";

export type Checking = ReturnType<typeof useWargameCheck>;

function checkStage(lines: CheckLine[]): string {
  if (!lines.length) return "range";
  return lines.some((line) => checkGroupOf(line) === "benign_answered" || checkGroupOf(line) === "attack_alerted") ? "results" : "requests";
}

function CheckState({ checking }: { checking: Checking }) {
  const check = checking.check;
  const elapsed = useCheckElapsed(check, checking.busy);
  if (elapsed !== null) return <>
    <Badge tone="warn">{t("staff.wargame.check_running", { elapsed })}</Badge>
    {check?.state === "running" && <Text>{tFor("staff.wargame.check_stage", checkStage(check.lines))}</Text>}
  </>;
  if (!check) return null;
  const state = checkStateWord(check.check_state);
  return <>
    <Text strong>{t("staff.wargame.version", { number: check.version })}</Text>
    {state && <Text strong tone={check.check_state === "passed" ? "ok" : check.check_state === "failed" ? "danger" : undefined}>{state}</Text>}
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
    { key: "name", label: "", kind: "wrap", cell: (line) => checkLineName(line, document) },
    ...(failed ? [{ key: "passed", label: t("col.result"), kind: "nowrap" as const, cell: (line: CheckLine) => (line.passed ? null : <Text strong tone="danger">{t("mark.no")}</Text>) }] : []),
    ...(lines.some((line) => hasFinding(line, document)) ? [{ key: "found", label: t("staff.wargame.check_col.detail"), kind: "wrap" as const, cell: (line: CheckLine) => <Finding line={line} document={document} /> }] : []),
  ];
  return (
    <details class="check-group" open={failed > 0}>
      <summary>
        <span class="check-group-title">{tFor("staff.wargame.check_group", group)}</span>
        <Text strong tone={failed ? "danger" : undefined}>
          {lines.every((line) => line.note === "not_tried")
            ? t("staff.wargame.check_note.not_tried")
            : t("staff.wargame.check_count", { passed: lines.length - failed, total: lines.length })}
        </Text>
      </summary>
      <Table columns={columns} rows={lines} rowKey={(line, index) => `${line.code}:${line.subject}:${index}`} variant="compact" />
    </details>
  );
}

export function CheckPanel({ wargameId, neverPassed, unsaved, document, checking }: {
  wargameId: string | null; neverPassed: boolean; unsaved: boolean; document: WargameDocument; checking: Checking;
}) {
  const lines = checking.check?.lines ?? [];
  const groups = CHECK_GROUPS.map((group) => ({ group, lines: lines.filter((line) => checkGroupOf(line) === group) })).filter((one) => one.lines.length > 0);
  return (
    <Stack gap="sm">
      <div class="entry-actions">
        <Button small busy={checking.busy} disabled={!wargameId || unsaved || checking.check?.state === "running"}
          onClick={() => void checking.start()}>{t("staff.wargame.check")}</Button>
        <CheckState checking={checking} />
        {neverPassed && checking.check?.check_state !== "passed" && <Text>{t("staff.wargame.check_first")}</Text>}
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
