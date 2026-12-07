import type { Schemas } from "../../api/client";
import { t, type ShownError } from "../../strings";
import { Button, Checkbox, EditorGroup, FieldNote, Input, Row, Select, Stack, Text } from "../../ui";
import { textUnder } from "./document";

export type MissionStep = Schemas["MissionStep"];

export const CHECK_KINDS = ["request", "command", "loot"] as const;
export type CheckKind = (typeof CHECK_KINDS)[number];

const KIND_LABELS = {
  request: "staff.round.mission.request",
  command: "staff.round.mission.command",
  loot: "staff.round.mission.loot",
} as const;

export function checkParts(check: string): { kind: CheckKind; value: string } {
  const [head = "", ...rest] = check.trim().split(" ");
  const kind = CHECK_KINDS.find((one) => one === head) ?? "request";
  return { kind, value: rest.join(" ").trim() };
}

export function checkText(kind: CheckKind, value: string): string {
  return kind === "loot" ? "loot" : `${kind} ${value.trim()}`;
}

export function freshKey(steps: MissionStep[]): string {
  const taken = new Set(steps.map((step) => step.key));
  let number = steps.length + 1;
  while (taken.has(`step-${number}`)) number += 1;
  return `step-${number}`;
}

export interface MissionsEditorProps {
  missions: MissionStep[] | null | undefined;
  defaults: MissionStep[];
  onMissions: (missions: MissionStep[] | null) => void;
  errors: ShownError[];
}

function StepRow({ step, index, onStep, onRemove, errors }: { step: MissionStep; index: number; onStep: (step: MissionStep) => void; onRemove: () => void; errors: ShownError[] }) {
  const { kind, value } = checkParts(step.check);
  const note = textUnder(errors, `round.missions[${index}]`);
  return (
    <Stack gap="sm">
      <Row wide>
        <Input value={step.name} aria-label={t("staff.round.mission_name")} placeholder={t("staff.round.mission_name")} bad={Boolean(note)}
          onValue={(name) => onStep({ ...step, name })} />
        <Select value={kind} label={t("staff.round.mission_kind")}
          options={CHECK_KINDS.map((one) => ({ value: one, label: t(KIND_LABELS[one]) }))}
          onValue={(chosen) => onStep({ ...step, check: checkText(chosen as CheckKind, chosen === "request" && !value ? "/" : value) })} />
        {kind !== "loot" && (
          <Input mono value={value} aria-label={t("staff.round.mission_value")} placeholder={t("staff.round.mission_value")}
            onValue={(typed) => onStep({ ...step, check: checkText(kind, typed) })} />
        )}
        <Button small onClick={onRemove}>{t("staff.remove")}</Button>
      </Row>
      {note && <FieldNote>{note}</FieldNote>}
    </Stack>
  );
}

export function MissionsEditor({ missions, defaults, onMissions, errors }: MissionsEditorProps) {
  const own = missions ?? null;
  return (
    <EditorGroup label={t("staff.round.missions")} wide>
      <Stack gap="sm">
        <Checkbox checked={own === null} label={t("staff.round.missions_default")}
          onChecked={(on) => onMissions(on ? null : defaults.map((step) => ({ ...step })))} />
        {own === null
          ? defaults.map((step, index) => <Text key={step.key}>{`${index + 1}. ${step.name}`}</Text>)
          : own.map((step, index) => (
            <StepRow key={step.key} step={step} index={index} errors={errors}
              onStep={(changed) => onMissions(own.map((one, which) => (which === index ? changed : one)))}
              onRemove={() => onMissions(own.filter((_, which) => which !== index))} />
          ))}
        {own !== null && (
          <span>
            <Button small icon="plus" onClick={() => onMissions([...own, { key: freshKey(own), name: "", check: "request /" }])}>{t("staff.round.mission_add")}</Button>
          </span>
        )}
        <FieldNote>{textUnder(errors.filter((error) => error.path === "round.missions"), "round.missions")}</FieldNote>
      </Stack>
    </EditorGroup>
  );
}
