import { useEffect, useState } from "preact/hooks";
import { to } from "../../links";
import type { PageProps } from "../../routes";
import { here, moveTo, navigate, usePlace } from "../../router";
import { StaffPage } from "../../shell/StaffPage";
import { t, type StringKey } from "../../strings";
import { Button, Split, Stack } from "../../ui";
import { useImports, type Imported } from "../../panes/staff/ProblemImport";
import { QuickWargame } from "../../panes/staff/QuickWargame";
import { ReadyRanges } from "../../panes/staff/ReadyRanges";
import { WargameEditor } from "../../panes/staff/WargameEditor";
import { WargameList } from "../../panes/staff/WargameList";
import { WargameProblems } from "../../panes/staff/WargameProblems";
import { NEW, QUICK, wargamePlace, type WargamePlace } from "../../panes/staff/wargamePlace";

interface Made extends Imported {
  said: StringKey;
}

export function Wargames(_props: PageProps) {
  const at = wargamePlace(usePlace());
  const [changes, setChanges] = useState(0);
  const [made, setMade] = useState<Made | null>(null);
  const said = made && made.wargame === at.wargame && made.problem === at.problem ? made.said : null;
  useEffect(() => {
    if (!said) setMade(null);
  }, [at.wargame, at.problem]);
  const changed = () => setChanges((was) => was + 1);
  const settledAt = (address: (now: WargamePlace) => string) => {
    changed();
    const now = wargamePlace(here());
    if (now.wargame === at.wargame) moveTo(address(now), true);
  };
  const imports = useImports((one) => {
    changed();
    setMade({ ...one, said: "staff.imported" });
    navigate(to.staffWargame(one.wargame, one.problem === null ? {} : { tab: "problems", problem: one.problem }));
  });
  const saved = (id: string) => {
    if (id === at.wargame) return changed();
    setMade({ wargame: id, problem: null, said: "staff.saved" });
    settledAt((now) => to.staffWargame(id, { tab: now.tab }));
  };
  const quicklyMade = (id: string, started: boolean) => (started ? settledAt(() => to.staffWargame(id)) : changed());
  const opened = () => {
    if (at.wargame === null) return <ReadyRanges version={changes} onChanged={changed} />;
    if (at.wargame === QUICK) {
      return <QuickWargame onWritten={quicklyMade}><Button href={to.staffWargame(NEW)}>{t("staff.quick.by_hand")}</Button></QuickWargame>;
    }
    return (
      <WargameEditor key={at.wargame} wargameId={at.wargame === NEW ? null : at.wargame} said={at.problem === null ? said : null}
        onSaved={saved} onChanged={changed} onDeleted={() => settledAt(() => to.staffWargames())}>
        {at.wargame !== NEW && <WargameProblems wargameId={at.wargame} problem={at.problem} said={said} onChanged={changed}
          onMade={(one) => setMade({ ...one, said: "staff.saved" })} />}
      </WargameEditor>
    );
  };
  return (
    <StaffPage section="nav.staff.wargames">
      <Stack gap="md">
        {imports.errors}
        <Split list={<WargameList at={at} version={changes} problemImport={() => imports.button("problem", "link")} actions={<>
          {imports.button("wargame")}
          <Button tone="primary" small href={to.staffWargame(QUICK)}>{t("staff.wargames.new")}</Button>
        </>} />}>
          {opened()}
        </Split>
      </Stack>
    </StaffPage>
  );
}
