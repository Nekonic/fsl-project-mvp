import { useState } from "preact/hooks";
import { to } from "../../links";
import type { PageProps } from "../../routes";
import { here, moveTo, navigate, usePlace } from "../../router";
import { StaffPage } from "../../shell/StaffPage";
import { errorLine, t } from "../../strings";
import { Button, ErrorList, Notice, Split, Stack } from "../../ui";
import { ImportButton } from "../../panes/staff/ProblemImport";
import { ReadyRanges } from "../../panes/staff/ReadyRanges";
import { WargameEditor } from "../../panes/staff/WargameEditor";
import { useWargameImport, WargameList } from "../../panes/staff/WargameList";
import { WargameProblems } from "../../panes/staff/WargameProblems";
import { wargameFieldName } from "../../panes/staff/wargameDocument";
import { NEW, wargamePlace, type WargamePlace } from "../../panes/staff/wargamePlace";

export function Wargames(_props: PageProps) {
  const at = wargamePlace(usePlace());
  const [changes, setChanges] = useState(0);
  const changed = () => setChanges((was) => was + 1);
  const settledAt = (address: (now: WargamePlace) => string) => {
    changed();
    const now = wargamePlace(here());
    if (now.wargame === at.wargame) moveTo(address(now), true);
  };
  const imported = useWargameImport((id) => {
    changed();
    navigate(to.staffWargame(id));
  });
  return (
    <StaffPage section="nav.staff.wargames">
      <Stack gap="md">
        {imported.errors.length > 0 && (
          <Notice tone="danger" title={t("staff.import_errors_title")}>
            <ErrorList items={imported.errors.map((error) => ({ path: wargameFieldName(error.path), text: errorLine(error) }))} />
          </Notice>
        )}
        <Split list={<WargameList at={at} version={changes} actions={<>
          <ImportButton busy={imported.busy} onFile={(file) => void imported.pick(file)} />
          <Button tone="primary" small href={to.staffWargame(NEW)}>{t("staff.wargames.new")}</Button>
        </>} />}>
          {at.wargame === null
            ? <ReadyRanges version={changes} onChanged={changed} />
            : <WargameEditor key={at.wargame} wargameId={at.wargame === NEW ? null : at.wargame}
              onSaved={(id) => (id === at.wargame ? changed() : settledAt((now) => to.staffWargame(id, { tab: now.tab })))}
              onChanged={changed}
              onDeleted={() => settledAt(() => to.staffWargames())}>
              {at.wargame !== NEW && <WargameProblems wargameId={at.wargame} problem={at.problem} version={changes} onChanged={changed} />}
            </WargameEditor>}
        </Split>
      </Stack>
    </StaffPage>
  );
}
