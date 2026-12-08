import { useEffect, useState } from "preact/hooks";
import { haveCsrf } from "../api/client";
import { useAction, useResource, useSession } from "../api/hooks";
import { to } from "../links";
import type { PageProps } from "../routes";
import { usePlace } from "../router";
import { AuthCard, useLeaveWhenSignedIn } from "../shell/AuthCard";
import { Turnstile, TURNSTILE_SIGN_IN_ACTION } from "../shell/Turnstile";
import { fieldErrors, formErrors, t } from "../strings";
import { Button, Field, Form, FormErrorLines, Input } from "../ui";

const CREDENTIAL_FIELDS = ["username", "password"];

export function safeNext(next: string | null): string {
  if (!next) return to.home();
  if (next.startsWith("/") && !next.startsWith("//") && !next.includes("\\") && !next.startsWith("/login")) return next;
  return to.home();
}

export function Login(_props: PageProps) {
  const place = usePlace();
  const session = useSession();
  const signIn = useAction("post", "/api/auth/login/");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [challenged, setChallenged] = useState(false);
  const [token, setToken] = useState("");
  const settings = useResource("/api/auth/signup/", challenged ? {} : null);
  const siteKey = settings.data?.turnstile_site_key ?? "";
  const askedForCheck = signIn.error?.has("turnstile_required") ?? false;
  useLeaveWhenSignedIn(safeNext(place.search.get("next")));
  useEffect(() => {
    void haveCsrf();
  }, []);
  useEffect(() => {
    if (askedForCheck) setChallenged(true);
  }, [askedForCheck]);

  const waitingForCheck = challenged && ((settings.loading && !settings.data) || (siteKey !== "" && token === ""));
  const send = async (checked: string) => {
    const said = await signIn.run({ body: { username, password, turnstile: challenged ? checked : "" } });
    if (said) session.signedIn(said);
  };
  const submit = () => {
    if (!waitingForCheck) void send(token);
  };
  const takeToken = (given: string) => {
    setToken(given);
    if (given && askedForCheck && !signIn.busy) void send(given);
  };

  const byField = fieldErrors(signIn.error);
  const signUpLink = <Button tone="link" href={to.signup()}>{t("auth.sign_up")}</Button>;
  return (
    <AuthCard page={t("page.login")} title={t("auth.title")} foot={<>{t("auth.no_account")} {signUpLink}</>}>
      <Form onSubmit={submit}>
        <Field label={t("auth.username")} error={byField.username}>
          <Input value={username} onValue={setUsername} name="username" autoFocus autoComplete="username" autoCapitalize="off"
            spellcheck={false} required bad={Boolean(byField.username)} />
        </Field>
        <Field label={t("auth.password")} error={byField.password}>
          <Input value={password} onValue={setPassword} name="password" type="password" autoComplete="current-password" required
            bad={Boolean(byField.password)} />
        </Field>
        {challenged && siteKey && <Turnstile siteKey={siteKey} action={TURNSTILE_SIGN_IN_ACTION} onToken={takeToken} resetOn={signIn.error} />}
        <FormErrorLines lines={signIn.error?.has("too_many") ? [t("auth.too_fast")] : formErrors(signIn.error, CREDENTIAL_FIELDS)} />
        <Button tone="primary" type="submit" block busy={signIn.busy} disabled={waitingForCheck}>{t(signIn.busy ? "auth.signing_in" : "auth.submit")}</Button>
      </Form>
    </AuthCard>
  );
}
