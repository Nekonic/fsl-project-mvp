import type { ComponentChildren } from "preact";
import { useRef, useState } from "preact/hooks";
import { api, type ApiError } from "../../api/client";
import { useResource } from "../../api/hooks";
import { onceFree, useLeaving } from "../../onceFree";
import { errorText, fieldErrors, formErrors, t } from "../../strings";
import { Badge, Button, Card, ErrorList, Field, FieldNote, Fields, Form, Input, Row } from "../../ui";
import type { Checking } from "./CheckPanel";
import { ImageField } from "./ImageField";
import {
  checkFinding, checkLineName, quickFailure, quickFieldsOf, quickWargame, sameQuickFields, wargameDraftOf, type QuickFields, type StoredWargame,
} from "./wargameDocument";
import { failedAs, useCheckElapsed, type CheckRun } from "./wargameRange";

export interface QuickWargameProps {
  fields: QuickFields;
  onFields: (fields: QuickFields) => void;
  stored?: StoredWargame;
  checkHref?: string;
  checking?: Checking;
  refusal?: string;
  onWritten: (now: StoredWargame, started: boolean) => void;
  byHand: ComponentChildren;
  children?: ComponentChildren;
}

const FIELDS = ["wargame.name", "document.image"];

export function QuickWargame({ fields, onFields, stored, checkHref, checking, refusal, onWritten, byHand, children }: QuickWargameProps) {
  const images = useResource("/api/staff/images/", {});
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState<ApiError | undefined>(undefined);
  const made = useRef(stored?.id);
  const leaving = useLeaving();
  const run = checking?.check ?? (stored?.version?.check_result as CheckRun | null | undefined) ?? null;
  const elapsed = useCheckElapsed(run, busy);
  const running = run?.state === "running";
  const underWay = running || run?.state === "passed";
  const locked = busy || underWay;

  const written = async (given: QuickFields): Promise<StoredWargame> => {
    if (!made.current) return api.post("/api/staff/wargames/", { body: quickWargame(given) });
    const params = { wargame_id: made.current };
    const now = await api.get("/api/staff/wargames/{wargame_id}/", { params });
    if (sameQuickFields(quickFieldsOf(now), given)) return now;
    return api.put("/api/staff/wargames/{wargame_id}/", { params, body: { ...quickWargame(given, now), base_revision: now.revision } });
  };

  const make = async () => {
    const given = { ...fields, name: fields.name.trim() };
    let now: StoredWargame | undefined;
    let started = false;
    onFields(given);
    setRefused(undefined);
    setBusy(true);
    try {
      const { id } = now = await written(given);
      made.current = id;
      onWritten(now, false);
      await onceFree(() => api.post("/api/staff/wargames/{wargame_id}/check/", { params: { wargame_id: id } }), leaving);
      started = true;
    } catch (failed) {
      const told = failedAs(failed);
      if (!told.has("check_running")) setRefused(told);
    }
    await checking?.reload();
    setBusy(false);
    if (now) onWritten(now, started);
  };

  const under = fieldErrors(refused);
  const failure = checking?.error ? errorText(checking.error) : run?.state === "failed" && !locked && quickFailure(run.lines);
  const failedLines = failure === t("staff.quick.failed.other") && stored ? run!.lines.filter((line) => !line.passed) : [];
  const wrong = (!locked && refusal) || (refused ? formErrors(refused, FIELDS).join(" ") : failure);
  return (
    <Card pad="md">
      <Form onSubmit={() => void make()}>
        <Fields disabled={locked}>
          <Field label={t("staff.wargame.name")} error={under["wargame.name"]}>
            <Input value={fields.name} bad={Boolean(under["wargame.name"])} onValue={(name) => onFields({ ...fields, name })} />
          </Field>
          <ImageField images={images} value={fields.image} error={under["document.image"]} onValue={(image) => onFields({ ...fields, image })} />
        </Fields>
        <Row>
          <Button type="submit" tone="primary" busy={busy} disabled={locked}>{t("staff.quick.make")}</Button>
          {elapsed !== null && <Badge tone="warn">{t("staff.wargame.check_running", { elapsed })}</Badge>}
          {byHand}
          {!underWay && children}
        </Row>
        <FieldNote>{wrong}</FieldNote>
        {wrong === failure && stored && (
          <ErrorList items={failedLines.map((line) => {
            const { document } = wargameDraftOf(stored);
            return { path: checkLineName(line, document), text: checkFinding(line, document).text, href: checkHref };
          })} />
        )}
      </Form>
    </Card>
  );
}
