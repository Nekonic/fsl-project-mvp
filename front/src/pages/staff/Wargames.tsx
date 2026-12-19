import { useState } from "preact/hooks";
import { to } from "../../links";
import type { PageProps } from "../../routes";
import { navigate } from "../../router";
import { AppPage } from "../../shell/AppPage";
import { errorLine, t } from "../../strings";
import { Button, ErrorList, Notice, PageBody, Section, Split, Stack } from "../../ui";
import { ImportButton } from "../../panes/staff/ProblemImport";
import { ReadyRanges } from "../../panes/staff/ReadyRanges";
import { WargameEditor } from "../../panes/staff/WargameEditor";
import { useWargameImport, WargameList } from "../../panes/staff/WargameList";
import { wargameFieldName } from "../../panes/staff/wargameDocument";

const NEW_WARGAME = "new";

export function Wargames({ params }: PageProps) {
  const [changes, setChanges] = useState(0);
  const changed = () => setChanges((was) => was + 1);
  const opened = params.id === NEW_WARGAME ? null : params.id ? params.id : undefined;
  const imported = useWargameImport((id) => {
    changed();
    navigate(to.staffWargame(id));
  });
  return (
    <AppPage title={t("page.staff.wargames")} crumbs={[{ label: t("page.staff.wargames") }]}>
      <PageBody>
        <Stack gap="md">
          <Section
            actions={<>
              <ImportButton busy={imported.busy} onFile={(file) => void imported.pick(file)} />
              <Button tone="primary" href={to.staffWargame(NEW_WARGAME)}>{t("staff.wargames.new")}</Button>
            </>} />
          {imported.errors.length > 0 && (
            <Notice tone="danger" title={t("staff.import_errors_title")}>
              <ErrorList items={imported.errors.map((error) => ({ path: wargameFieldName(error.path), text: errorLine(error) }))} />
            </Notice>
          )}
          <ReadyRanges version={changes} onChanged={changed} />
          <Split list={<WargameList current={opened ?? null} version={changes} />}>
            {opened === undefined
              ? null
              : <WargameEditor key={params.id} wargameId={opened}
                onSaved={(id) => { changed(); if (id !== opened) navigate(to.staffWargame(id), true); }}
                onChanged={changed}
                onDeleted={() => { changed(); navigate(to.staffWargames(), true); }} />}
          </Split>
        </Stack>
      </PageBody>
    </AppPage>
  );
}
