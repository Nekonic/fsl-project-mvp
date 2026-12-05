import { useState } from "preact/hooks";
import { to } from "../../links";
import type { PageProps } from "../../routes";
import { navigate, usePlace } from "../../router";
import { AppPage } from "../../shell/AppPage";
import { t } from "../../strings";
import { Button, PageBody, Section, Stack, Text } from "../../ui";
import { PostureEditor } from "../../panes/staff/PostureEditor";
import { PostureList } from "../../panes/staff/PostureList";

const NEW_POSTURE = "new";

function postureHref(id: number | typeof NEW_POSTURE): string {
  return `${to.staffPostures()}?id=${id}`;
}

function copyHref(id: number): string {
  return `${postureHref(NEW_POSTURE)}&from=${id}`;
}

function idOf(asked: string | null): number | null {
  const id = Number(asked);
  return asked && Number.isInteger(id) && id > 0 ? id : null;
}

export function Postures(_props: PageProps) {
  const place = usePlace();
  const asked = place.search.get("id");
  const copyOf = idOf(place.search.get("from"));
  const opened = asked === NEW_POSTURE ? null : idOf(asked);
  const editing = asked === NEW_POSTURE || opened !== null;
  const [named, setNamed] = useState<{ id: number; name: string } | null>(null);
  const openedName = opened !== null && named?.id === opened ? named.name : "";
  const crumbs = editing
    ? [{ label: t("page.staff.postures"), href: to.staffPostures() }, { label: opened === null ? t("staff.posture.new_title") : openedName }]
    : [{ label: t("page.staff.postures") }];
  return (
    <AppPage title={t("page.staff.postures")} crumbs={crumbs}>
      <PageBody>
        <Stack gap="md">
          {!editing && (
            <Section large title={t("page.staff.postures")}
              actions={<Button tone="primary" href={postureHref(NEW_POSTURE)}>{t("staff.postures.new")}</Button>}>
              <Text>{t("staff.postures.lead")}</Text>
            </Section>
          )}
          {editing
            ? <PostureEditor key={`${asked}-${copyOf ?? ""}`} postureId={opened} copyOf={opened === null ? copyOf : null} copyHref={copyHref}
              onName={(id, name) => setNamed({ id, name })}
              onSaved={(id) => { if (id !== opened) navigate(postureHref(id), true); }} />
            : <PostureList hrefOf={postureHref} />}
        </Stack>
      </PageBody>
    </AppPage>
  );
}
