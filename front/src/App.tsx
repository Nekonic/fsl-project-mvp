import { useEffect, useMemo, useState } from "preact/hooks";
import { api, ApiError, onSignedOut, type Schemas } from "./api/client";
import { SessionContext, refusesTheViewer, type Session } from "./api/hooks";
import { to } from "./links";
import { Login } from "./pages/Login";
import { resolve } from "./routes";
import { navigate, usePlace, wouldAsk } from "./router";
import { t } from "./strings";
import { Notice, PageBody } from "./ui";
import { useWargames } from "./wargame";

export const SIGNED_IN_KEY = "cr_signed_in";
export const ME_AGAIN_AFTER_MS = 3_000;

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
  const [unreachable, setUnreachable] = useState(false);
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
    let again: ReturnType<typeof setTimeout> | undefined;
    const answered = (said: Schemas["Me"] | undefined) => {
      rememberSignedIn(said !== undefined);
      if (!current) return;
      setMe(said);
      setUnreachable(false);
      setLoading(false);
    };
    setLoading(true);
    const askMe = () => api.get("/api/me/").then(answered, (failed: unknown) => {
      if (failed instanceof ApiError && refusesTheViewer(failed)) {
        answered(undefined);
      } else if (current) {
        setUnreachable(true);
        again = setTimeout(askMe, ME_AGAIN_AFTER_MS);
      }
    });
    void askMe();
    return () => {
      current = false;
      clearTimeout(again);
    };
  }, [asked, ask]);
  useEffect(() => onSignedOut(() => {
    rememberSignedIn(false);
    setMe(undefined);
  }), []);
  return useMemo(() => ({
    me, loading, unreachable, reload: () => {
      setLoading(true);
      setAsked((was) => was + 1);
    },
    signedIn: (said: Schemas["Me"]) => {
      rememberSignedIn(true);
      setMe(said);
      setLoading(false);
      setUnreachable(false);
    },
  }), [me, loading, unreachable]);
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
  const refused = !session.loading && ((access === "member" && !session.me) || (access === "staff" && !session.me?.is_staff));
  const mustChange = !session.loading && Boolean(session.me?.must_change_password) && place.path !== to.password();
  const holdsUnsaved = () => refused && !session.me && wouldAsk(to.login());
  const held = holdsUnsaved();
  useEffect(() => {
    if (!found) navigate(to.home(), true);
    else if (mustChange) navigate(to.password(place.search.get("next")), true);
    else if (refused && !holdsUnsaved()) navigate(session.me ? to.home() : to.login(location.pathname + location.search + location.hash), true);
  }, [found, refused, mustChange]);

  if (!found || (refused && !held) || mustChange) return null;
  if (session.loading && access !== "public") return session.unreachable ? <PageBody><Notice tone="danger">{t("error.network")}</Notice></PageBody> : null;
  const Page = found.route.page;
  return (
    <SessionContext.Provider value={session}>
      {held && <Login params={{}} />}
      <div hidden={held} style={{ display: "contents" }}><Page params={found.params} /></div>
    </SessionContext.Provider>
  );
}
