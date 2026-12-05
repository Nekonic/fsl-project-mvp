import { useEffect } from "preact/hooks";
import { ErrorNotice, Loading, PickList } from "../../ui";
import { grouped, usePostures, useWargames, wargameLabel } from "./catalog";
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

export interface PostureListProps {
  current: number | null;
  version: number;
  hrefOf: (id: number) => string;
}

export function PostureList({ current, version, hrefOf }: PostureListProps) {
  const postures = usePostures();
  const { wargames, loading: wargamesLoading } = useWargames();
  const { reload } = postures;
  useEffect(() => {
    if (version) reload();
  }, [version, reload]);
  if (postures.loading && !postures.data) return <Loading>{t("common.loading")}</Loading>;
  if (postures.error) return <ErrorNotice error={postures.error} />;
  const seen = postures.data ?? [];
  if (!seen.some((posture) => !leftByAcceptance(posture))) return null;
  if (wargamesLoading) return <Loading>{t("common.loading")}</Loading>;
  const item = (posture: Posture) => ({
    id: posture.id,
    title: posture.name,
    sub: [t("staff.posture.line", { count: Object.keys(posture.waf_files).length })],
    href: hrefOf(posture.id),
    current: posture.id === current,
  });
  const kept = seen.filter((posture) => !leftByAcceptance(posture));
  const groups = grouped(kept, (posture) => posture.wargame, wargames).map((group) => ({
    title: wargameLabel(group.wargame),
    items: group.items.map(item),
  }));
  if (!kept.length) return null;
  return <PickList count={t("common.count", { count: kept.length })} groups={groups} />;
}
