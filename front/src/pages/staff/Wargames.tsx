import { useEffect, useState } from "preact/hooks";
import { to } from "../../links";
import type { PageProps } from "../../routes";
import { here, moveTo, navigate, useLeaveGuard, usePlace } from "../../router";
import { StaffPage } from "../../shell/StaffPage";
import { t, type StringKey } from "../../strings";
import { Button, Split, Stack } from "../../ui";
import { useImports, type Imported } from "../../panes/staff/ProblemImport";
import { QuickWargame } from "../../panes/staff/QuickWargame";
import { ReadyRanges } from "../../panes/staff/ReadyRanges";
import { WargameEditor } from "../../panes/staff/WargameEditor";
import { WargameList } from "../../panes/staff/WargameList";
import { NO_QUICK_FIELDS, quickFieldsOf, sameQuickFields, type StoredWargame } from "../../panes/staff/wargameDocument";
import { WargameProblems } from "../../panes/staff/WargameProblems";
import { NEW, QUICK, wargamePlace, type WargamePlace } from "../../panes/staff/wargamePlace";

interface Made extends Imported {
  said: StringKey;
}

export function Wargames(_props: PageProps) {
  const at = wargamePlace(usePlace());
  const [changes, setChanges] = useState(0);
  const [made, setMade] = useState<Made | null>(null);
  const [typed, setTyped] = useState(NO_QUICK_FIELDS);
  const [unchecked, setUnchecked] = useState<StoredWargame | null>(null);
  const said = made && made.wargame === at.wargame && made.problem === at.problem ? made.said : null;
  useEffect(() => {
    if (!said) setMade(null);
  }, [at.wargame, at.problem]);
  useEffect(() => {
    if (at.wargame === QUICK) return;
    setTyped(NO_QUICK_FIELDS);
    setUnchecked(null);
  }, [at.wargame]);
  const unsaved = at.wargame === QUICK && !sameQuickFields(typed, unchecked ? quickFieldsOf(unchecked) : NO_QUICK_FIELDS);
  const editorOf = unchecked?.id ?? NEW;
  useLeaveGuard(unsaved ? t("staff.unsaved") : null, (place) => {
    const next = wargamePlace(place).wargame;
    return next === QUICK || (next === NEW && editorOf === NEW);
  });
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
  const quicklyMade = (now: StoredWargame, started: boolean) => {
    if (started) return settledAt(() => to.staffWargame(now.id));
    setUnchecked(now);
    changed();
  };
  const opened = () => {
    if (at.wargame === null) return <ReadyRanges version={changes} onChanged={changed} />;
    if (at.wargame === QUICK) {
      return (
        <QuickWargame fields={typed} onFields={setTyped} onWritten={quicklyMade}
          byHand={<Button href={to.staffWargame(editorOf)}>{t("staff.quick.by_hand")}</Button>} />
      );
    }
    return (
      <WargameEditor key={at.wargame} wargameId={at.wargame === NEW ? null : at.wargame} typed={typed} said={at.problem === null ? said : null}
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
