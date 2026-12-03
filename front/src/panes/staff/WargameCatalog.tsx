import type { Schemas } from "../../api/client";
import { t } from "../../strings";
import { Badge, Stack, Table, Text, type Column } from "../../ui";
import type { Wargame } from "./catalog";

type CaseLine = Schemas["CaseLine"];
type ObjectiveLine = Schemas["ObjectiveName"];

function caseKind(line: CaseLine): string {
  if (!line.malicious) return t("case_kind.benign");
  return line.tool_case ? t("case_kind.tool") : t("case_kind.attack");
}

const CASE_COLUMNS: Column<CaseLine>[] = [
  { key: "title", label: t("col.case"), kind: "strong", cell: (line) => <Stack gap="sm"><span>{line.title}</span><Text mono small tone="muted">{line.name}</Text></Stack> },
  { key: "kind", label: t("col.case_kind"), kind: "nowrap", cell: (line) => caseKind(line) },
  { key: "recorded", label: t("staff.catalog.recorded"), kind: "nowrap", cell: (line) => line.recorded ? <Badge tone="ok">{t("staff.catalog.recorded_yes")}</Badge> : <Badge tone="muted">{t("staff.catalog.recorded_no")}</Badge> },
  { key: "expect", label: t("staff.catalog.expect"), kind: "wrap", cell: (line) => line.expect ? <Text mono small>{line.expect}</Text> : <Text tone="faint">—</Text> },
];

const OBJECTIVE_COLUMNS: Column<ObjectiveLine>[] = [
  { key: "name", label: t("staff.catalog.objective"), kind: "strong", cell: (line) => <Stack gap="sm"><span>{line.name}</span><Text mono small tone="muted">{line.key}</Text></Stack> },
  { key: "category", label: t("staff.catalog.category"), kind: "nowrap", cell: (line) => line.category },
  { key: "difficulty", label: t("staff.catalog.difficulty"), kind: "nowrap", cell: (line) => String(line.difficulty) },
];

export function WargameCatalog({ wargame }: { wargame: Wargame | undefined }) {
  if (!wargame) return null;
  return (
    <details class="case-request">
      <summary>{t("staff.catalog.title")}</summary>
      <Stack gap="sm">
        <Text tone="muted" small>{t("staff.catalog.lead")}</Text>
        <Table columns={OBJECTIVE_COLUMNS} rows={wargame.objectives ?? []} rowKey={(line) => line.key} variant="grid" empty={t("staff.catalog.none")} />
        <Table columns={CASE_COLUMNS} rows={wargame.cases ?? []} rowKey={(line) => line.name} variant="grid" empty={t("staff.catalog.none")} />
      </Stack>
    </details>
  );
}
