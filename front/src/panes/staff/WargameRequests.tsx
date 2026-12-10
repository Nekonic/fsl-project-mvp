import { useEffect, useState } from "preact/hooks";
import { errorText, t, tFor, type ShownError } from "../../strings";
import { Button, Checkbox, Chips, Code, EditorGroup, Field, FieldNote, FormGrid, Input, Stack, Table, Text, TextArea, type Column } from "../../ui";
import { cx } from "../../ui/classes";
import { minutesSeconds } from "../../format";
import { useSecondsWhile } from "../../elapsed";
import { textUnder } from "./document";
import {
  blankEntry, commandOf, commandText, requestOf, requestText, type HttpRequest, type Objective, type RequestEntry, type TriedAlert,
  type TriedKind, type TryAnswer, type WargameDocument,
} from "./wargameDocument";
import { tryKey, type TryHeld } from "./wargameRange";

export interface RequestListProps {
  kind: TriedKind;
  document: WargameDocument;
  errors: ShownError[];
  tries: Record<string, TryHeld>;
  trying: string | null;
  canTry: boolean;
  onEntries: (entries: RequestEntry[]) => void;
  onTry: (entry: RequestEntry) => void;
}

const LISTS = { benign: "benign_requests", attack: "attack_requests" } as const;

export function entrySummary(entry: RequestEntry): string {
  if (entry.tool) return commandText(entry.tool, entry.args);
  const request = entry.request;
  return request ? `${request.method ?? "GET"} ${request.path ?? ""}` : "";
}

export function RequestList({ kind, document, errors, tries, trying, canTry, onEntries, onTry }: RequestListProps) {
  const list = LISTS[kind];
  const entries = document[list];
  const [added, setAdded] = useState<string[]>([]);
  return (
    <EditorGroup label={t(kind === "attack" ? "staff.wargame.attack" : "staff.wargame.benign")} wide>
      <div class="entry-list">
        {entries.map((entry, index) => (
          <RequestRow key={entry.name} kind={kind} entry={entry} objectives={document.objectives} at={`document.${list}[${index}]`}
            errors={errors} held={tries[tryKey(kind, entry.name)]} trying={trying} canTry={canTry} opened={added.includes(entry.name)}
            onEntry={(changed) => onEntries(entries.map((one, which) => (which === index ? changed : one)))}
            onRemove={() => onEntries(entries.filter((_, which) => which !== index))}
            onTry={() => onTry(entry)} />
        ))}
      </div>
      <span>
        <Button small icon="plus" onClick={() => {
          const made = blankEntry(document, kind);
          setAdded((was) => [...was, made.name]);
          onEntries([...entries, made]);
        }}>{t("staff.wargame.request_add")}</Button>
      </span>
      <FieldNote>{textUnder(errors.filter((error) => error.path === `document.${list}`), `document.${list}`)}</FieldNote>
    </EditorGroup>
  );
}

interface RequestRowProps {
  kind: TriedKind;
  entry: RequestEntry;
  objectives: Objective[];
  at: string;
  errors: ShownError[];
  held: TryHeld | undefined;
  trying: string | null;
  canTry: boolean;
  opened: boolean;
  onEntry: (entry: RequestEntry) => void;
  onRemove: () => void;
  onTry: () => void;
}

function sameRequest(one: HttpRequest | undefined, other: HttpRequest | undefined): boolean {
  return JSON.stringify(one ?? null) === JSON.stringify(other ?? null);
}

function RequestRow({ kind, entry, objectives, at, errors, held, trying, canTry, opened, onEntry, onRemove, onTry }: RequestRowProps) {
  const note = textUnder(errors, at);
  const runsTool = entry.tool !== undefined;
  const busy = trying === tryKey(kind, entry.name);
  const sendingFor = useSecondsWhile(busy);
  const prefetch = entry.request?.prefetch;
  const setRequest = (request: HttpRequest) => onEntry({ ...entry, request });
  const setPrefetch = (patch: Partial<NonNullable<HttpRequest["prefetch"]>>) => {
    const next = { from: prefetch?.from ?? "", pattern: prefetch?.pattern ?? "", ...patch };
    const { prefetch: _dropped, ...rest } = entry.request ?? { path: "/" };
    setRequest(next.from || next.pattern ? { ...rest, prefetch: next } : rest);
  };
  const sendsAs = (tool: boolean) => {
    if (tool === runsTool) return;
    const { request: _request, tool: _tool, args: _args, ...rest } = entry;
    onEntry(tool ? { ...rest, tool: "", args: [] } : { ...rest, request: { method: "GET", path: "/" } });
  };
  return (
    <details class={cx("entry-row", note && "is-bad")} open={opened || Boolean(note) || Boolean(held)}>
      <summary>
        <span class="entry-title">{entry.title || entry.name}</span>
        <span class="entry-line">{entrySummary(entry)}</span>
      </summary>
      <div class="entry-body">
        <FormGrid>
          <Field wide label={t("staff.wargame.request_title")} error={textUnder(errors, `${at}.title`)}>
            <Input value={entry.title ?? ""} onValue={(title) => onEntry({ ...entry, title })} />
          </Field>
          {kind === "attack" && (
            <EditorGroup label={t("staff.wargame.sends")} wide>
              <Chips value={runsTool ? "tool" : "request"} label={t("staff.wargame.sends")}
                options={[{ value: "request", label: t("staff.wargame.sends.request") }, { value: "tool", label: t("staff.wargame.sends.tool") }]}
                onValue={(chosen) => sendsAs(chosen === "tool")} />
            </EditorGroup>
          )}
          {runsTool
            ? <Field wide label={t("staff.wargame.command")} error={textUnder(errors, `${at}.tool`) ?? textUnder(errors, `${at}.args`)}>
              <CommandInput tool={entry.tool} args={entry.args} onCommand={(tool, args) => onEntry({ ...entry, tool, args })} />
            </Field>
            : <>
              <Field wide label={t("staff.wargame.request")} error={textUnder(errors, `${at}.request`)}>
                <RawRequest request={entry.request} onRequest={setRequest} />
              </Field>
              <Field label={t("staff.wargame.prefetch_from")}>
                <Input mono value={prefetch?.from ?? ""} onValue={(from) => setPrefetch({ from })} />
              </Field>
              <Field label={t("staff.wargame.prefetch_pattern")}>
                <Input mono value={prefetch?.pattern ?? ""} onValue={(pattern) => setPrefetch({ pattern })} />
              </Field>
            </>}
          {kind === "benign" && <>
            <Field label={t("staff.wargame.expected_status")} error={textUnder(errors, `${at}.expected_status`)}>
              <Input mono inputMode="numeric" value={entry.expected_status ?? ""} onValue={(typed) => {
                const { expected_status: _old, ...rest } = entry;
                const status = Number.parseInt(typed, 10);
                onEntry(typed.trim() && !Number.isNaN(status) ? { ...rest, expected_status: status } : rest);
              }} />
            </Field>
            <Field label={t("staff.wargame.expected_text")} error={textUnder(errors, `${at}.expected_text`)}>
              <Input value={entry.expected_text ?? ""} onValue={(typed) => {
                const { expected_text: _old, ...rest } = entry;
                onEntry(typed ? { ...rest, expected_text: typed } : rest);
              }} />
            </Field>
          </>}
          {kind === "attack" && <>
            <Field wide label={t("staff.wargame.expect")} error={textUnder(errors, `${at}.expect`)}>
              <Input mono value={entry.expect ?? ""} onValue={(typed) => {
                const { expect: _old, ...rest } = entry;
                onEntry(typed ? { ...rest, expect: typed } : rest);
              }} />
            </Field>
            <EditorGroup label={t("staff.wargame.aimed")} wide>
              <div class="chips">
                {objectives.map((objective) => (
                  <Checkbox key={objective.key} label={objective.name || objective.key} checked={(entry.objectives ?? []).includes(objective.key)}
                    onChecked={(checked) => onEntry({
                      ...entry,
                      objectives: checked ? [...(entry.objectives ?? []), objective.key] : (entry.objectives ?? []).filter((key) => key !== objective.key),
                    })} />
                ))}
              </div>
              <FieldNote>{textUnder(errors, `${at}.objectives`)}</FieldNote>
            </EditorGroup>
          </>}
        </FormGrid>
        <FieldNote>{textUnder(errors.filter((error) => error.path === at), at)}</FieldNote>
        <div class="entry-actions">
          <Button small tone="primary" busy={busy} disabled={!canTry || (trying !== null && !busy)} onClick={onTry}>{t("staff.wargame.try")}</Button>
          {busy && <Text>{t("staff.wargame.trying", { elapsed: minutesSeconds(sendingFor) })}</Text>}
          <span class="entry-actions-end">
            <Button small onClick={onRemove}>{t("staff.remove")}</Button>
          </span>
        </div>
        {held?.error && <FieldNote>{errorText(held.error)}</FieldNote>}
        {held?.answer && <TryAnswerView kind={kind} answer={held.answer} expect={entry.expect ?? ""}
          onPick={(alert) => onEntry({ ...entry, expect: alert.signature })} />}
      </div>
    </details>
  );
}

function RawRequest({ request, onRequest }: { request: HttpRequest | undefined; onRequest: (request: HttpRequest) => void }) {
  const [typed, setTyped] = useState(() => requestText(request));
  useEffect(() => {
    if (!sameRequest(requestOf(typed, request?.prefetch), request)) setTyped(requestText(request));
  }, [request]);
  return (
    <TextArea mono rows={Math.max(2, typed.split("\n").length)} value={typed} label={t("staff.wargame.request")}
      onValue={(text) => { setTyped(text); onRequest(requestOf(text, request?.prefetch)); }} />
  );
}

function CommandInput({ tool, args, onCommand }: { tool: string | undefined; args: string[] | undefined; onCommand: (tool: string, args: string[]) => void }) {
  const [typed, setTyped] = useState(() => commandText(tool, args));
  useEffect(() => {
    const read = commandOf(typed);
    if (read.tool !== (tool ?? "") || JSON.stringify(read.args) !== JSON.stringify(args ?? [])) setTyped(commandText(tool, args));
  }, [tool, args]);
  return (
    <Input mono value={typed} aria-label={t("staff.wargame.command")}
      onValue={(text) => { setTyped(text); const read = commandOf(text); onCommand(read.tool, read.args); }} />
  );
}

export interface TryAnswerViewProps {
  kind: TriedKind;
  answer: TryAnswer;
  expect: string;
  onPick: (alert: TriedAlert) => void;
}

export function TryAnswerView({ kind, answer, expect, onPick }: TryAnswerViewProps) {
  const alerts = answer.alerts;
  const columns: Column<TriedAlert>[] = [
    { key: "engine", label: t("staff.wargame.alert_col.engine"), kind: "nowrap", cell: (alert) => tFor("engine", alert.engine) },
    { key: "rule", label: t("staff.wargame.alert_col.rule"), kind: "mono", cell: (alert) => alert.rule },
    { key: "signature", label: t("staff.wargame.alert_col.signature"), kind: "wrap", cell: (alert) => (expect && alert.signature.includes(expect) ? <Text strong>{alert.signature}</Text> : alert.signature) },
    { key: "count", label: t("staff.wargame.alert_col.count"), kind: "num", cell: (alert) => t("staff.wargame.try.count", { count: alert.count }) },
    ...(kind === "attack" ? [{ key: "pick", label: "", kind: "end" as const, cell: (alert: TriedAlert) => <Button small onClick={() => onPick(alert)}>{t("staff.wargame.pick")}</Button> }] : []),
  ];
  const facts: Array<[string, string]> = [];
  if (answer.status !== null) facts.push([t("staff.wargame.try.status"), String(answer.status)]);
  if (kind === "benign") facts.push([t("staff.wargame.try.answered"), t(answer.answered ? "mark.yes" : "mark.no")]);
  if (kind === "attack") facts.push([t("staff.wargame.try.lost"), answer.lost.map((one) => one.name).join(", ")]);
  if (answer.already_lost.length) facts.push([t("staff.wargame.try.already_lost"), answer.already_lost.map((one) => one.name).join(", ")]);
  if (answer.judge_error) facts.push([t("staff.wargame.try.judge_error"), answer.judge_error]);
  facts.push([t("staff.wargame.try.alerts"), t("staff.wargame.try.count", { count: alerts.reduce((sum, alert) => sum + alert.count, 0) })]);
  return (
    <div class="try-answer">
      <dl class="facts-inline">{facts.map(([name, value]) => <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}</dl>
      {alerts.length > 0 && <Table columns={columns} rows={alerts} rowKey={(alert) => `${alert.engine}:${alert.rule}:${alert.signature}`} variant="compact" />}
      {answer.body && (
        <Stack gap="sm">
          <Text strong>{t(answer.status === null ? "staff.wargame.try.output" : "staff.wargame.try.body")}</Text>
          <Code wrap>{answer.truncated ? `${answer.body}…` : answer.body}</Code>
        </Stack>
      )}
    </div>
  );
}
