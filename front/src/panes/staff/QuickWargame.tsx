import type { ComponentChildren } from "preact";
import { useRef, useState } from "preact/hooks";
import { api, type ApiError } from "../../api/client";
import { errorText, fieldErrors, formErrors, t } from "../../strings";
import { Badge, Button, Card, Field, FieldNote, Fields, Form, Input, Row } from "../../ui";
import type { Checking } from "./CheckPanel";
import { dockerImageOf, quickFailure, quickFieldsOf, quickWargame, type StoredWargame } from "./wargameDocument";
import { failedAs, useCheckElapsed, type CheckRun } from "./wargameRange";

export interface QuickWargameProps {
  stored?: StoredWargame;
  checking?: Checking;
  refusal?: string;
  onWritten: (id: string, started: boolean) => void;
  children: ComponentChildren;
}

const FIELDS = ["wargame.name", "document.docker"];
const EXAMPLE_IMAGE = "dokuwiki/dokuwiki:stable";

function same(stored: StoredWargame, name: string, docker: string): boolean {
  const kept = quickFieldsOf(stored);
  return kept.name === name && kept.docker === docker;
}

export function QuickWargame({ stored, checking, refusal, onWritten, children }: QuickWargameProps) {
  const [fields, setFields] = useState(() => quickFieldsOf(stored));
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState<ApiError | undefined>(undefined);
  const made = useRef(stored?.id);
  const run = checking?.check ?? (stored?.version?.check_result as CheckRun | null | undefined) ?? null;
  const elapsed = useCheckElapsed(run);
  const running = run?.state === "running";
  const underWay = running || run?.state === "passed";
  const locked = busy || underWay;

  const written = async (given: typeof fields): Promise<StoredWargame> => {
    if (!made.current) return api.post("/api/staff/wargames/", { body: quickWargame(given) });
    const params = { wargame_id: made.current };
    const now = await api.get("/api/staff/wargames/{wargame_id}/", { params });
    if (same(now, given.name, given.docker)) return now;
    return api.put("/api/staff/wargames/{wargame_id}/", { params, body: { ...quickWargame(given, now), base_revision: now.revision } });
  };

  const make = async () => {
    const given = { name: fields.name.trim(), docker: dockerImageOf(fields.docker) };
    let started = false;
    setFields(given);
    setRefused(undefined);
    setBusy(true);
    try {
      made.current = (await written(given)).id;
      await api.post("/api/staff/wargames/{wargame_id}/check/", { params: { wargame_id: made.current } });
      started = true;
    } catch (failed) {
      const told = failedAs(failed);
      if (!told.has("check_running")) setRefused(told);
    }
    await checking?.reload();
    setBusy(false);
    if (made.current) onWritten(made.current, started);
  };

  const under = fieldErrors(refused);
  const failure = checking?.error ? errorText(checking.error) : run?.state === "failed" && !locked && quickFailure(run.lines);
  const wrong = (!locked && refusal) || (refused ? formErrors(refused, FIELDS).join(" ") : failure);
  return (
    <Card pad="md">
      <Form onSubmit={() => void make()}>
        <Fields disabled={locked}>
          <Field label={t("staff.wargame.name")} error={under["wargame.name"]}>
            <Input value={fields.name} bad={Boolean(under["wargame.name"])} onValue={(name) => setFields({ ...fields, name })} />
          </Field>
          <Field label={t("staff.quick.docker")} error={under["document.docker"]}>
            <Input mono value={fields.docker} bad={Boolean(under["document.docker"])} placeholder={EXAMPLE_IMAGE} autoCapitalize="off" spellcheck={false}
              onValue={(docker) => setFields({ ...fields, docker })} />
          </Field>
        </Fields>
        <Row>
          <Button type="submit" tone="primary" busy={busy} disabled={locked}>{t("staff.quick.make")}</Button>
          {!underWay && children}
          {running && <Badge tone="warn">{t("staff.quick.making", { elapsed })}</Badge>}
        </Row>
        <FieldNote>{wrong}</FieldNote>
      </Form>
    </Card>
  );
}
