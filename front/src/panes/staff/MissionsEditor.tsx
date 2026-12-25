import type { Schemas } from "../../api/client";
import { t, tFor, type ShownError, type StringKey } from "../../strings";
import { Button, EditorGroup, Field, FieldNote, Input, Select, Stack } from "../../ui";
import { textUnder } from "./document";

export type MissionStep = Schemas["MissionStep"];

export const CHECK_KINDS = ["request", "command", "loot"] as const;
export type CheckKind = (typeof CHECK_KINDS)[number];

const KIND_LABELS = {
  request: "staff.round.mission.request",
  command: "staff.round.mission.command",
  loot: "staff.round.mission.loot",
} as const;

function checkParts(check: string): { kind: CheckKind; value: string } {
  const [head = "", ...rest] = check.trim().split(" ");
  const kind = CHECK_KINDS.find((one) => one === head) ?? "request";
  return { kind, value: rest.join(" ").trim() };
}

function checkText(kind: CheckKind, value: string): string {
  return kind === "loot" ? "loot" : `${kind} ${value.trim()}`;
}

function freshKey(steps: MissionStep[]): string {
  const taken = new Set(steps.map((step) => step.key));
  let number = steps.length + 1;
  while (taken.has(`step-${number}`)) number += 1;
  return `step-${number}`;
}

export interface MissionsEditorProps {
  missions: MissionStep[];
  onMissions: (missions: MissionStep[]) => void;
  errors: ShownError[];
  label?: StringKey;
  at?: string;
}

function StepRow({ step, index, at, onStep, onRemove, errors }: { step: MissionStep; index: number; at: string; onStep: (step: MissionStep) => void; onRemove: () => void; errors: ShownError[] }) {
  const { kind, value } = checkParts(step.check);
  const note = textUnder(errors, `${at}[${index}]`);
  const refused = (field: string) => Boolean(textUnder(errors, `${at}[${index}].${field}`));
  return (
    <Stack gap="sm">
      <div class="line-grid">
        <Field label={t("staff.round.mission_name")}>
          <Input value={step.name} bad={refused("name")} onValue={(name) => onStep({ ...step, name })} />
        </Field>
        <Field label={t("staff.round.mission_kind")}>
          <Select value={kind} options={CHECK_KINDS.map((one) => ({ value: one, label: t(KIND_LABELS[one]) }))}
            onValue={(chosen) => onStep({ ...step, check: checkText(chosen as CheckKind, chosen === "request" && !value ? "/" : value) })} />
        </Field>
        {kind === "loot" ? <span /> : (
          <Field label={tFor("staff.round.mission_value", kind)}>
            <Input mono value={value} bad={refused("check")} onValue={(typed) => onStep({ ...step, check: checkText(kind, typed) })} />
          </Field>
        )}
        <Button small onClick={onRemove}>{t("staff.remove")}</Button>
      </div>
      {note && <FieldNote>{note}</FieldNote>}
    </Stack>
  );
}

export function MissionsEditor({ missions, onMissions, errors, label = "staff.round.missions", at = "round.missions" }: MissionsEditorProps) {
  return (
    <EditorGroup label={t(label)} wide>
      <Stack gap="sm">
        {missions.map((step, index) => (
          <StepRow key={step.key} step={step} index={index} at={at} errors={errors}
            onStep={(changed) => onMissions(missions.map((one, which) => (which === index ? changed : one)))}
            onRemove={() => onMissions(missions.filter((_, which) => which !== index))} />
        ))}
        <span>
          <Button small icon="plus" onClick={() => onMissions([...missions, { key: freshKey(missions), name: "", check: "request /" }])}>{t("staff.round.mission_add")}</Button>
        </span>
        <FieldNote>{textUnder(errors.filter((error) => error.path === at), at)}</FieldNote>
      </Stack>
    </EditorGroup>
  );
}
