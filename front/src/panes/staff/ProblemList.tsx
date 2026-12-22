import type { ComponentChildren } from "preact";
import { useEffect } from "preact/hooks";
import type { Schemas } from "../../api/client";
import { useResource } from "../../api/hooks";
import { to } from "../../links";
import { ErrorNotice, Loading, PickList, type PickItem } from "../../ui";
import { t, tFor } from "../../strings";
import { leftByTests } from "./document";

type ProblemLine = Schemas["StaffProblem"];
type TitledProblem = Pick<ProblemLine, "id" | "wargame" | "title" | "published">;

export function latestPerTitle<Problem extends TitledProblem>(problems: Problem[], current: number | null): Problem[] {
  const sameTitle = (one: Problem, other: Problem) => one.wargame === other.wargame && one.title.trim() === other.title.trim();
  return problems.filter((problem) => problem.id === current || problem.published
    || !problems.some((other) => other !== problem && sameTitle(problem, other) && other.id > problem.id));
}

export function problemsOf<Problem extends TitledProblem>(problems: Problem[], wargame: string, current: number | null): Problem[] {
  const own = problems.filter((problem) => problem.wargame === wargame && (problem.id === current || !leftByTests(problem.title)));
  return latestPerTitle(own, current).sort((one, two) => one.id - two.id);
}

export function problemItem(problem: ProblemLine, current: number | null): PickItem {
  return {
    id: problem.id,
    title: problem.title,
    state: problem.published ? undefined : { tone: "warn", text: t("staff.unpublished") },
    href: to.staffWargame(problem.wargame, { tab: "problems", problem: problem.id }),
    current: problem.id === current,
  };
}

export function ProblemList({ wargameId, version, actions }: { wargameId: string; version: number; actions: ComponentChildren }) {
  const problems = useResource("/api/staff/problems/", {});
  const { reload } = problems;
  useEffect(() => {
    if (version) reload();
  }, [version, reload]);
  if (problems.error) return <ErrorNotice error={problems.error} />;
  if (!problems.data) return <Loading>{t("common.loading")}</Loading>;
  const items = problemsOf(problems.data, wargameId, null).map((problem) => ({ ...problemItem(problem, null), sub: [tFor("side", problem.side)] }));
  return <PickList actions={actions} groups={[{ items }]} />;
}
