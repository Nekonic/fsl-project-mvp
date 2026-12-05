import { Card, ErrorNotice, Link, Loading, Table, type Column } from "../../ui";
import { navigate } from "../../router";
import { grouped, usePostures, useWargames, wargameLabel } from "./catalog";
import { ruleCount } from "./document";
import { t } from "../../strings";
import type { Schemas } from "../../api/client";

type Posture = Schemas["Posture"];

const LEFT_BY_TESTS = /^(posture for |Cloud check |Live |Acceptance |봇 라운드 |게이트2 r\d+ |r\d+ )/;

export function leftByTests(name: string): boolean {
  return LEFT_BY_TESTS.test(name);
}

export function leftByAcceptance(posture: Pick<Posture, "name">): boolean {
  return leftByTests(posture.name);
}

export function idsCell(rules: string): string {
  const count = ruleCount(rules);
  return count ? t("staff.posture.rule_count", { count }) : t("staff.posture.ids_stock");
}

export function wafCell(files: Record<string, string>): string {
  const changed = Object.entries(files).filter(([, text]) => text.trim()).map(([path]) => path.split("/").pop() ?? path);
  return changed.length ? changed.join(", ") : t("staff.posture.waf_stock");
}

export interface PostureListProps {
  hrefOf: (id: number) => string;
}

export function PostureList({ hrefOf }: PostureListProps) {
  const postures = usePostures();
  const { wargames, loading: wargamesLoading } = useWargames();
  if (postures.loading && !postures.data) return <Loading>{t("common.loading")}</Loading>;
  if (postures.error) return <ErrorNotice error={postures.error} />;
  const kept = (postures.data ?? []).filter((posture) => !leftByAcceptance(posture));
  if (kept.length && wargamesLoading) return <Loading>{t("common.loading")}</Loading>;
  const rows = grouped(kept, (posture) => posture.wargame, wargames)
    .flatMap((group) => [...group.items].sort((one, two) => one.name.localeCompare(two.name)));
  const columns: Column<Posture>[] = [
    { key: "name", label: t("staff.posture.name"), kind: "strong", width: "26%", cell: (posture) => <Link href={hrefOf(posture.id)}>{posture.name}</Link> },
    { key: "wargame", label: t("col.wargame"), kind: "nowrap", width: "16%", cell: (posture) => wargameLabel(posture.wargame) },
    { key: "ids", label: t("pane.ids_rules"), kind: "nowrap", width: "14%", cell: (posture) => idsCell(posture.suricata_rules ?? "") },
    { key: "waf", label: t("staff.posture.waf_files"), kind: "break", cell: (posture) => wafCell(posture.waf_files) },
  ];
  return (
    <Card>
      <Table variant="grid" columns={columns} rows={rows} rowKey={(posture) => posture.id} onRow={(posture) => navigate(hrefOf(posture.id))} />
    </Card>
  );
}
