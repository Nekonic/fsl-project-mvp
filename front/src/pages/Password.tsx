import { useEffect, useState } from "preact/hooks";
import { useRowAction, useSession } from "../api/hooks";
import type { PageProps } from "../routes";
import { navigate, usePlace } from "../router";
import { AppPage } from "../shell/AppPage";
import { fieldErrors, formErrors, t } from "../strings";
import { Button, Card, CardTitle, Field, Form, FormErrorLines, Input, Notice, PageBody, PasswordInput, Stack } from "../ui";
import { safeNext } from "./Login";

const PASSWORD_FIELDS = ["current_password", "new_password"];
export const CHANGED_SHOWN_MS = 1_500;

export function Password(_props: PageProps) {
  const session = useSession();
  const after = safeNext(usePlace().search.get("next"));
  const change = useRowAction<"own", "post", "/api/auth/password/">("post", "/api/auth/password/");
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [changed, setChanged] = useState(false);
  const [forced] = useState(Boolean(session.me?.must_change_password));
  useEffect(() => {
    if (!changed) return undefined;
    const leaving = setTimeout(() => navigate(after, true), CHANGED_SHOWN_MS);
    return () => clearTimeout(leaving);
  }, [changed, after]);

  const submit = async () => {
    const said = await change.run("own", { body: { current_password: current, new_password: next } });
    if (said.ok && said.data) {
      session.signedIn(said.data);
      setChanged(true);
    }
  };

  const failed = change.errorFor("own");
  const byField = fieldErrors(failed);
  const bare = forced && !changed;
  return (
    <AppPage title={t("page.password")} bare={bare} crumbs={bare ? [] : [{ label: t("page.password") }]}>
      <PageBody narrow>
        <Card pad="md">
          {bare && <CardTitle>{t("password.title")}</CardTitle>}
          <Stack>
            {changed ? <Notice tone="ok">{t("password.changed")}</Notice> : (
            <Form onSubmit={() => void submit()}>
              <Field label={t(forced ? "password.temporary" : "password.current")} error={byField.current_password}>
                <Input value={current} onValue={setCurrent} name="current_password" type="password" autoComplete="current-password"
                  autoFocus required bad={Boolean(byField.current_password)} />
              </Field>
              <Field label={t("password.new")} error={byField.new_password}>
                <PasswordInput value={next} onValue={setNext} name="new_password" autoComplete="new-password" required
                  bad={Boolean(byField.new_password)} />
              </Field>
              <FormErrorLines lines={formErrors(failed, PASSWORD_FIELDS)} />
              <Button tone="primary" type="submit" block busy={change.busyFor("own")}>
                {t(change.busyFor("own") ? "password.changing" : "password.submit")}
              </Button>
            </Form>
            )}
          </Stack>
        </Card>
      </PageBody>
    </AppPage>
  );
}
