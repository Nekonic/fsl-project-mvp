import { useEffect } from "preact/hooks";
import { useResource } from "../../api/hooks";
import { to } from "../../links";
import { here, moveTo } from "../../router";
import { t, type StringKey } from "../../strings";
import { ErrorNotice, Loading } from "../../ui";
import { ProblemEditor } from "./ProblemEditor";
import type { Imported } from "./ProblemImport";
import { problemsOf } from "./WargameList";
import { NEW, wargamePlace, type WargamePlace } from "./wargamePlace";

export interface WargameProblemsProps {
  wargameId: string;
  problem: WargamePlace["problem"];
  said: StringKey | null;
  onChanged: () => void;
  onMade: (made: Imported) => void;
}

export function WargameProblems({ wargameId, problem, said, onChanged, onMade }: WargameProblemsProps) {
  if (problem === null) return <FirstProblem wargameId={wargameId} />;
  const settledAt = (next: number | null) => {
    onChanged();
    const now = wargamePlace(here());
    if (now.wargame !== wargameId || now.problem !== problem || next === problem) return;
    if (next !== null) onMade({ wargame: wargameId, problem: next });
    moveTo(to.staffWargame(wargameId, { tab: now.tab, problem: next }), true);
  };
  return (
    <ProblemEditor key={problem} wargameId={wargameId} problemId={problem === NEW ? null : problem} said={said}
      onSaved={settledAt} onDeleted={() => settledAt(null)} />
  );
}

function FirstProblem({ wargameId }: { wargameId: string }) {
  const problems = useResource("/api/staff/problems/", {});
  const first = problems.data && (problemsOf(problems.data, wargameId)[0]?.id ?? NEW);
  useEffect(() => {
    if (first) moveTo(to.staffWargame(wargameId, { tab: "problems", problem: first }), true, true);
  }, [first, wargameId]);
  return problems.error ? <ErrorNotice error={problems.error} /> : <Loading>{t("common.loading")}</Loading>;
}
