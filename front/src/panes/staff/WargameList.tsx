import type { ComponentChildren } from "preact";
import { useEffect } from "preact/hooks";
import type { Schemas } from "../../api/client";
import { useResource } from "../../api/hooks";
import { watchRange } from "../../api/watch";
import { to } from "../../links";
import { t } from "../../strings";
import { Button, ErrorNotice, Loading, PickList, Row, Stack, type PickItem } from "../../ui";
import { checkStateWord, wargameNumber, type WargameLine } from "./wargameDocument";
import { NEW, type WargamePlace } from "./wargamePlace";

type ProblemLine = Schemas["StaffProblem"];

export function problemsOf(problems: ProblemLine[], wargame: string): ProblemLine[] {
  return problems.filter((problem) => problem.wargame === wargame).sort((one, two) => one.id - two.id);
}

function problemItem(problem: ProblemLine, opened: number | null): PickItem {
  return {
    id: problem.id,
    title: problem.title,
    state: problem.published ? undefined : { tone: "warn", text: t("staff.unpublished") },
    href: to.staffWargame(problem.wargame, { tab: "problems", problem: problem.id }),
    current: problem.id === opened,
  };
}

export function wargameLineSub(line: Pick<WargameLine, "version" | "passed_version">): string[] {
  const version = line.version;
  const running = version?.check_result?.state === "running";
  const state = checkStateWord(running ? "running" : version?.check_state ?? "");
  const latest = version ? [t("staff.wargame.version", { number: version.number }), state].filter(Boolean).join(" ") : "";
  const passed = line.passed_version !== null && line.passed_version !== version?.number ? t("staff.wargame.passed_version", { number: line.passed_version }) : "";
  return [latest, passed].filter(Boolean);
}

export interface WargameListProps {
  at: WargamePlace;
  version: number;
  actions: ComponentChildren;
  problemImport?: (wargame: string) => ComponentChildren;
}

export function WargameList({ at, version, actions, problemImport }: WargameListProps) {
  const listed = useResource("/api/staff/wargames/", {});
  const problems = useResource("/api/staff/problems/", {});
  const { reload } = listed;
  const { reload: reloadProblems } = problems;
  useEffect(() => {
    if (!version) return;
    reload();
    reloadProblems();
  }, [version, reload, reloadProblems]);
  const checking = (listed.data ?? []).some((line) => line.version?.check_result?.state === "running");
  useEffect(() => (checking ? watchRange(() => {
    reload();
    reloadProblems();
  }) : undefined), [checking, reload, reloadProblems]);
  if (listed.error) return <ErrorNotice error={listed.error} />;
  if (!listed.data || (!problems.data && !problems.error)) return <Loading>{t("common.loading")}</Loading>;
  const opened = at.tab === "problems" && typeof at.problem === "number" ? at.problem : null;
  const wargames = [...listed.data].sort((one, two) => wargameNumber(one.id) - wargameNumber(two.id) || one.id.localeCompare(two.id));
  return (
    <Stack>
      {problems.error && <ErrorNotice error={problems.error} />}
      <PickList beside title={at.wargame !== null && t("col.wargame")} actions={actions} groups={wargames.map((line) => ({
        head: {
          id: line.id,
          title: `${line.id} ${line.name}`,
          sub: wargameLineSub(line),
          href: to.staffWargame(line.id),
          current: line.id === at.wargame && opened === null,
        },
        title: t("col.problem"),
        action: <Row>
          {problemImport?.(line.id)}
          <Button tone="link" small icon="plus" href={to.staffWargame(line.id, { tab: "problems", problem: NEW })}>{t("staff.problems.new")}</Button>
        </Row>,
        items: problemsOf(problems.data ?? [], line.id).map((problem) => problemItem(problem, opened)),
      }))} />
    </Stack>
  );
}
