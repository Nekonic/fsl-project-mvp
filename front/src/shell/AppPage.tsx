import type { ComponentChildren } from "preact";
import { useEffect } from "preact/hooks";
import { announceSignedOut, api } from "../api/client";
import { useSession } from "../api/hooks";
import { to } from "../links";
import { brandLabel, homeCrumb, signOutLabel, topNav, visitorNav } from "../nav";
import { askToLeave, moveTo, usePlace } from "../router";
import { t } from "../strings";
import { PageShell, TopNav, type Crumb, type NavLink } from "../ui";

export interface AppPageProps {
  title?: string;
  crumbs?: Crumb[];
  band?: ComponentChildren;
  bare?: boolean;
  children: ComponentChildren;
}

export async function signOut(): Promise<void> {
  if (!askToLeave(to.login())) return;
  try {
    await api.post("/api/auth/logout/");
  } finally {
    moveTo(to.login(), true);
    announceSignedOut();
  }
}

export function WaitingBeside({ label }: { label: string }) {
  const waiting = useSession().me?.pending_accounts;
  return <>{label}{waiting ? <span class="nav-count" title={t("users.pending")}>{waiting}</span> : null}</>;
}

export function AppPage({ title, crumbs, band, bare, children }: AppPageProps) {
  const { me } = useSession();
  const place = usePlace();
  useEffect(() => {
    const before = document.title;
    document.title = title ? `${title} - ${t(brandLabel)}` : t(brandLabel);
    return () => {
      document.title = before;
    };
  }, [title]);
  const signOutLink: NavLink = { label: t(signOutLabel), onClick: () => void signOut() };
  const links: NavLink[] = !me
    ? bare ? [] : visitorNav.map((entry) => ({ label: t(entry.label), href: entry.href }))
    : bare ? [signOutLink] : [
      ...topNav.filter((entry) => !entry.staff || me.is_staff).map((entry) => ({
        label: entry.staff ? <WaitingBeside label={t(entry.label)} /> : t(me.is_staff && entry.staffLabel ? entry.staffLabel : entry.label),
        href: entry.href, current: place.path.startsWith(entry.href),
      })),
      signOutLink,
    ];
  const shownCrumbs = crumbs && crumbs.length ? [{ label: t(homeCrumb), href: to.home() }, ...crumbs] : [];
  return (
    <PageShell console={band !== undefined} topnav={band ?? <TopNav brand={t(brandLabel)} home={to.home()} crumbs={shownCrumbs} links={links} />}>
      {children}
    </PageShell>
  );
}
