import { useState } from "preact/hooks";
import { useAction, useResource } from "../api/hooks";
import { to } from "../links";
import type { PageProps } from "../routes";
import { fieldErrors, formErrors, t } from "../strings";
import { Button, Field, Form, FormErrorLines, Input, PasswordInput, Prose } from "../ui";
import { AuthCard, useLeaveWhenSignedIn } from "../shell/AuthCard";
import { Turnstile } from "../shell/Turnstile";

const SIGN_UP_FIELDS = ["email", "username", "password"];

export function Signup(_props: PageProps) {
  const signUp = useAction("post", "/api/auth/signup/");
  const settings = useResource("/api/auth/signup/", {});
  const siteKey = settings.data?.turnstile_site_key ?? "";
  const [token, setToken] = useState("");
  const [email, setEmail] = useState("");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [sent, setSent] = useState<Record<string, string>>({});
  useLeaveWhenSignedIn(to.home());

  const typed: Record<string, string> = { email, username, password };
  const told = fieldErrors(signUp.error);
  const byField = Object.fromEntries(Object.entries(told).filter(([field]) => !(field in typed) || typed[field] === sent[field]));
  const waitingForCheck = (settings.loading && !settings.data) || (siteKey !== "" && token === "");
  const submit = () => {
    if (waitingForCheck) return;
    setSent(typed);
    void signUp.run({ body: { email, username, password, turnstile: token } });
  };
  return (
    <AuthCard page={t("page.signup")} title={t("signup.title")} foot={<Button tone="link" href={to.login()}>{t("signup.to_login")}</Button>}>
      {signUp.data
        ? <Prose>{t("signup.pending")}</Prose>
        : (
          <Form onSubmit={submit}>
            <Field label={t("auth.email")} error={byField.email}>
              <Input value={email} onValue={setEmail} name="email" type="email" autoFocus autoComplete="email" autoCapitalize="off"
                spellcheck={false} required bad={Boolean(byField.email)} />
            </Field>
            <Field label={t("auth.username")} error={byField.username}>
              <Input value={username} onValue={setUsername} name="username" autoComplete="username" autoCapitalize="off"
                spellcheck={false} required bad={Boolean(byField.username)} />
            </Field>
            <Field label={t("auth.password")} hint={t("signup.password_rule")} error={byField.password}>
              <PasswordInput value={password} onValue={setPassword} name="password" autoComplete="new-password" required
                bad={Boolean(byField.password)} />
            </Field>
            {siteKey && <Turnstile siteKey={siteKey} onToken={setToken} resetOn={signUp.error} />}
            <FormErrorLines lines={formErrors(signUp.error, SIGN_UP_FIELDS)} />
            <Button tone="primary" type="submit" block busy={signUp.busy} disabled={waitingForCheck}>{t("signup.submit")}</Button>
          </Form>
        )}
    </AuthCard>
  );
}
