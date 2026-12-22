import type { ComponentChildren } from "preact";
import { to } from "../links";
import { staffNav, type StaffSection } from "../nav";
import { t } from "../strings";
import { PageBody, SideMenu } from "../ui";
import { AppPage } from "./AppPage";

export function StaffPage({ section, children }: { section: StaffSection; children: ComponentChildren }) {
  return (
    <AppPage title={t(section)} crumbs={[{ label: t("nav.staff"), href: to.staff() }, { label: t(section) }]}>
      <PageBody wide>
        <SideMenu label={t("nav.staff")} links={staffNav.map((entry) => ({ label: t(entry.label), href: entry.href, current: entry.label === section }))}>
          {children}
        </SideMenu>
      </PageBody>
    </AppPage>
  );
}
