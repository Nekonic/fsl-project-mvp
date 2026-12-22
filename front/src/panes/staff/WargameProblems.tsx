import { to } from "../../links";
import { here, moveTo, navigate } from "../../router";
import { t } from "../../strings";
import { Button, Stack } from "../../ui";
import { ProblemEditor } from "./ProblemEditor";
import { ImportButton, ImportErrors, useProblemImport } from "./ProblemImport";
import { ProblemList } from "./ProblemList";
import { NEW, wargamePlace, type WargamePlace } from "./wargamePlace";

export interface WargameProblemsProps {
  wargameId: string;
  problem: WargamePlace["problem"];
  version: number;
  onChanged: () => void;
}

export function WargameProblems({ wargameId, problem, version, onChanged }: WargameProblemsProps) {
  const at = (opened: WargamePlace["problem"], wargame = wargameId) => to.staffWargame(wargame, { tab: "problems", problem: opened });
  const imported = useProblemImport((made) => {
    onChanged();
    navigate(at(made.id, made.wargame));
  });
  const settledAt = (next: number | null) => {
    onChanged();
    const now = wargamePlace(here());
    if (now.wargame === wargameId && now.problem === problem && next !== problem) moveTo(to.staffWargame(wargameId, { tab: now.tab, problem: next }), true);
  };
  if (problem !== null) {
    return (
      <ProblemEditor key={problem} wargameId={wargameId} problemId={problem === NEW ? null : problem}
        onSaved={settledAt} onDeleted={() => settledAt(null)} />
    );
  }
  return (
    <Stack>
      <ImportErrors errors={imported.errors} />
      <ProblemList wargameId={wargameId} version={version} actions={<>
        <ImportButton busy={imported.busy} onFile={(file) => void imported.pick(file)} />
        <Button tone="primary" small href={at(NEW)}>{t("staff.problems.new")}</Button>
      </>} />
    </Stack>
  );
}
