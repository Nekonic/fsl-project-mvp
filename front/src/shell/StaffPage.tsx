import type { ComponentChildren } from "preact";
import { to } from "../links";
import { staffNav, type StaffSection } from "../nav";
import { t } from "../strings";
import { PageBody, SideMenu } from "../ui";
import { AppPage, WaitingBeside } from "./AppPage";

export function StaffPage({ section, children }: { section: StaffSection; children: ComponentChildren }) {
  return (
    <AppPage title={t(section)} crumbs={[{ label: t("nav.staff"), href: to.staff() }, { label: t(section) }]}>
      <PageBody wide>
        <SideMenu label={t("nav.staff")} links={staffNav.map(({ label, href }) => ({
          label: label === "nav.staff.users" ? <WaitingBeside label={t(label)} /> : t(label), href, current: label === section,
        }))}>
          {children}
        </SideMenu>
      </PageBody>
    </AppPage>
  );
}
