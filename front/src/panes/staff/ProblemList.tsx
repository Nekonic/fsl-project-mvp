import { useEffect } from "preact/hooks";
import { to } from "../../links";
import { useResource } from "../../api/hooks";
import { ErrorNotice, Loading, PickList } from "../../ui";
import { rememberWargames, wargameName } from "../../wargame";
import { grouped } from "./document";
import { t, tFor } from "../../strings";

const LEFT_BY_TESTS = /^(Cloud check |Live |Acceptance |봇 라운드 |게이트2 r\d+ |r\d+ )/;

export function leftByTests(title: string): boolean {
  return LEFT_BY_TESTS.test(title);
}

export interface ProblemListProps {
  current: number | null;
  version: number;
}

type StaffProblemLine = { id: number; wargame: string; title: string; published: boolean };

export function latestPerTitle<Problem extends StaffProblemLine>(problems: Problem[], current: number | null): Problem[] {
  const sameTitle = (one: Problem, other: Problem) => one.wargame === other.wargame && one.title.trim() === other.title.trim();
  return problems.filter((problem) => problem.id === current || problem.published
    || !problems.some((other) => other !== problem && sameTitle(problem, other) && other.id > problem.id));
}

export function ProblemList({ current, version }: ProblemListProps) {
  const problems = useResource("/api/staff/problems/", {});
  const wargames = useResource("/api/staff/wargames/", {});
  rememberWargames(wargames.data);
  const seen = problems.data ?? [];
  const { reload } = problems;
  useEffect(() => {
    if (version) reload();
  }, [version, reload]);
  if ((problems.loading && !problems.data) || (wargames.loading && !wargames.data)) return <Loading>{t("common.loading")}</Loading>;
  if (problems.error) return <ErrorNotice error={problems.error} />;
  const kept = latestPerTitle(seen.filter((problem) => problem.id === current || !leftByTests(problem.title)), current);
  const groups = grouped(kept.slice().sort((one, two) => one.id - two.id), (problem) => problem.wargame, wargames.data ?? []).map((group) => ({
    title: wargameName(group.wargame),
    items: group.items.map((problem) => ({
      id: problem.id,
      title: problem.title,
      sub: [tFor("side", problem.side)],
      state: problem.published ? undefined : { tone: "warn" as const, text: t("staff.unpublished") },
      href: to.staffProblem(problem.id),
      current: problem.id === current,
    })),
  }));
  return <PickList groups={groups} />;
}
