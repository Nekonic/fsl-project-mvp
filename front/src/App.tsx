import { useEffect, useMemo, useState } from "preact/hooks";
import { api, ApiError, onSignedOut, type Schemas } from "./api/client";
import { SessionContext, type Session } from "./api/hooks";
import { to } from "./links";
import { Login } from "./pages/Login";
import { resolve } from "./routes";
import { navigate, usePlace, wouldAsk } from "./router";
import { useWargames } from "./wargame";

export const SIGNED_IN_KEY = "cr_signed_in";

function signedInBefore(): boolean {
  try {
    return localStorage.getItem(SIGNED_IN_KEY) === "1";
  } catch {
    return true;
  }
}

function rememberSignedIn(signedIn: boolean): void {
  try {
    if (signedIn) localStorage.setItem(SIGNED_IN_KEY, "1");
    else localStorage.removeItem(SIGNED_IN_KEY);
  } catch {
    return;
  }
}

function useMe(): Session {
  const [me, setMe] = useState<Schemas["Me"] | undefined>(undefined);
  const [loading, setLoading] = useState(true);
  const [asked, setAsked] = useState(0);
  const [askedAtOpen] = useState(signedInBefore);
  const ask = asked > 0 || askedAtOpen;
  useEffect(() => {
    if (!ask) {
      setMe(undefined);
      setLoading(false);
      return undefined;
    }
    let current = true;
    setLoading(true);
    api.get("/api/me/")
      .then((said) => {
        rememberSignedIn(true);
        if (current) setMe(said);
      })
      .catch((failed: unknown) => {
        if (failed instanceof ApiError && failed.status >= 400 && failed.status < 500) rememberSignedIn(false);
        if (current) setMe(undefined);
      })
      .finally(() => current && setLoading(false));
    return () => {
      current = false;
    };
  }, [asked, ask]);
  useEffect(() => onSignedOut(() => {
    rememberSignedIn(false);
    setMe(undefined);
  }), []);
  return useMemo(() => ({
    me, loading, reload: () => {
      setLoading(true);
      setAsked((was) => was + 1);
    },
    signedIn: (said: Schemas["Me"]) => {
      rememberSignedIn(true);
      setMe(said);
      setLoading(false);
    },
  }), [me, loading]);
}

export function App() {
  const place = usePlace();
  const found = resolve(place.path);
  const session = useMe();
  useWargames(Boolean(session.me));
  const readingAhead = session.loading && found?.route.access !== "public" ? found : undefined;
  useEffect(() => {
    readingAhead?.route.readAhead?.(readingAhead.params);
  }, [readingAhead?.route, place.path]);

  const access = found?.route.access ?? "member";
  const refused = !session.loading && access !== "public" && (!session.me || (access === "staff" && !session.me.is_staff));
  const mustChange = !session.loading && Boolean(session.me?.must_change_password) && place.path !== to.password();
  const holdsUnsaved = () => refused && !session.me && wouldAsk(to.login());
  const held = holdsUnsaved();
  useEffect(() => {
    if (!found) navigate(to.home(), true);
    else if (mustChange) navigate(to.password(), true);
    else if (refused && !holdsUnsaved()) navigate(session.me ? to.home() : to.login(location.pathname + location.search + location.hash), true);
  }, [found, refused, mustChange]);

  if (!found || (refused && !held) || mustChange || (session.loading && access !== "public")) return null;
  const Page = found.route.page;
  return (
    <SessionContext.Provider value={session}>
      {held && <Login params={{}} />}
      <div hidden={held} style={{ display: "contents" }}><Page params={found.params} /></div>
    </SessionContext.Provider>
  );
}
