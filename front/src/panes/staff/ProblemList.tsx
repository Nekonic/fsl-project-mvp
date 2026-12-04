import { useEffect } from "preact/hooks";
import { to } from "../../links";
import { ErrorNotice, Loading, PickList } from "../../ui";
import { grouped, useStaffProblems, useWargames, wargameLabel } from "./catalog";
import { t, tFor } from "../../strings";
import { leftByTests } from "./PostureList";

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
  const problems = useStaffProblems();
  const { wargames, loading: wargamesLoading } = useWargames();
  const seen = problems.data ?? [];
  const { reload } = problems;
  useEffect(() => {
    if (version) reload();
  }, [version, reload]);
  if ((problems.loading && !problems.data) || wargamesLoading) return <Loading>{t("common.loading")}</Loading>;
  if (problems.error) return <ErrorNotice error={problems.error} />;
  const kept = latestPerTitle(seen.filter((problem) => problem.id === current || !leftByTests(problem.title)), current);
  const groups = grouped(kept.slice().sort((one, two) => one.id - two.id), (problem) => problem.wargame, wargames).map((group) => ({
    title: wargameLabel(group.wargame),
    items: group.items.map((problem) => ({
      id: problem.id,
      no: problem.id,
      title: problem.title,
      sub: [tFor("side", problem.side)],
      badge: problem.published ? { tone: "ok" as const, text: t("staff.published") } : { tone: "neutral" as const, text: t("staff.unpublished") },
      href: to.staffProblem(problem.id),
      current: problem.id === current,
    })),
  }));
  return <PickList title={t("staff.problems.list")} count={t("common.count", { count: kept.length })} groups={groups} />;
}
