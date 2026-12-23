import type { ComponentChildren } from "preact";
import { SessionContext } from "../api/hooks";

export function SignedIn({ user, staff = false, children }: { user: string; staff?: boolean; children: ComponentChildren }) {
  const me = { user, approved: true, is_staff: staff, must_change_password: false, pending_accounts: staff ? 0 : null };
  return <SessionContext.Provider value={{ me, loading: false, reload: () => undefined, signedIn: () => undefined }}>{children}</SessionContext.Provider>;
}
