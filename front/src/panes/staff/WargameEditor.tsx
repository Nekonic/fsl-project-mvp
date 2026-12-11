import { useEffect, useState } from "preact/hooks";
import { api, ApiError } from "../../api/client";
import { useAction, useResource } from "../../api/hooks";
import { minutesSeconds } from "../../format";
import { ELAPSED_TICK_MS, useSecondsWhile } from "../../elapsed";
import { useServerNow } from "../../api/serverClock";
import { useLeaveGuard } from "../../router";
import { errorLine, errorText, t, tFor, type ShownError } from "../../strings";
import {
  Badge, Button, CodeEditor, EditorCard, EditorGroup, EditorHead, EditorSection, EditorStrip, ErrorList, ErrorNotice, Field, FieldNote,
  FormGrid, Input, Loading, PublishRow, Select, Stack, Table, Text, TextArea, type Column, type Option,
} from "../../ui";
import { downloadJson, textUnder } from "./document";
import { MissionsEditor } from "./MissionsEditor";
import { RequestList } from "./WargameRequests";
import {
  blankObjective, blankWargame, builtWargame, checkDetail, checkLineName, checkSubject, JUDGE_PARAMETER, JUDGES, judgedAs, nextWargameId, siteDomain,
  SITE_PORTS, wargameDraftOf, wargameFieldName, type CheckLine, type Judge, type Objective, type TryRange, type WargameDocument, type WargameDraft,
} from "./wargameDocument";
import { buildFailed, rangeOpen, useWargameCheck, useWritingRange } from "./wargameRange";

export interface WargameEditorProps {
  wargameId: string | null;
  onSaved: (id: string) => void;
  onChanged: () => void;
  onDeleted: () => void;
}

const HELD_APART = ["stale_revision", "in_use"];
const DERIVED = "document.judge_files";

function shownOnScreen(error: ShownError): boolean {
  return !HELD_APART.includes(error.code) && error.path !== DERIVED && !error.path.startsWith(`${DERIVED}[`);
}

export function WargameEditor({ wargameId, onSaved, onChanged, onDeleted }: WargameEditorProps) {
  const stored = useResource("/api/staff/wargames/{wargame_id}/", wargameId ? { params: { wargame_id: wargameId } } : null);
  const listed = useResource("/api/staff/wargames/", { query: { include_deleted: true } });
  const images = useResource("/api/staff/images/", {});
  const [draft, setDraft] = useState<WargameDraft | null>(null);
  const [baseline, setBaseline] = useState<string | null>(null);
  const [loadedRevision, setLoadedRevision] = useState<number | null>(null);
  const [errors, setErrors] = useState<ShownError[]>([]);
  const [saved, setSaved] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<ApiError | undefined>(undefined);
  const [exportError, setExportError] = useState<ApiError | undefined>(undefined);
  const create = useAction("post", "/api/staff/wargames/");
  const update = useAction("put", "/api/staff/wargames/{wargame_id}/");
  const saveError = wargameId ? update.error : create.error;
  const writing = useWritingRange(wargameId);
  const checking = useWargameCheck(wargameId, onChanged);

  useEffect(() => {
    if (!stored.data) return;
    const edited = draft !== null && baseline !== null && JSON.stringify(draft) !== baseline;
    if (edited && stored.data.revision === loadedRevision) return;
    const loaded = wargameDraftOf(stored.data);
    setDraft(loaded);
    setBaseline(JSON.stringify(loaded));
    setLoadedRevision(stored.data.revision);
  }, [stored.data]);
  useEffect(() => {
    if (wargameId !== null || draft !== null) return;
    const blank = blankWargame();
    setDraft(blank);
    setBaseline(JSON.stringify(blank));
  }, [wargameId, draft]);
  useEffect(() => {
    if (!saveError) return;
    setErrors(saveError.errors.filter(shownOnScreen));
  }, [saveError]);
  const unsaved = draft !== null && baseline !== null && JSON.stringify(draft) !== baseline;
  const release = useLeaveGuard(unsaved ? t("staff.unsaved") : null);

  if (wargameId !== null && stored.error) return <ErrorNotice error={stored.error} />;
  if (!draft) return <Loading>{t("common.loading")}</Loading>;

  const change = (patch: Partial<WargameDraft>) => {
    setDraft({ ...draft, ...patch });
    setSaved(false);
  };
  const changeWargame = (patch: Partial<WargameDraft["wargame"]>) => change({ wargame: { ...draft.wargame, ...patch } });
  const changeDocument = (patch: Partial<WargameDocument>) => change({ document: { ...draft.document, ...patch } });
  const stale = update.error?.has("stale_revision") ? update.error : undefined;
  const revision = stored.data?.revision;

  const runSave = async () => {
    const body = builtWargame(draft);
    const said = wargameId && revision !== undefined
      ? await update.run({ params: { wargame_id: wargameId }, body: { ...body, base_revision: revision } })
      : await create.run({ body });
    if (!said) return;
    setErrors([]);
    setSaved(true);
    release();
    const kept = wargameDraftOf(said);
    setDraft(kept);
    setBaseline(JSON.stringify(kept));
    setLoadedRevision(said.revision);
    if (wargameId) stored.setData(said);
    writing.refresh();
    void checking.reload();
    onSaved(said.id);
  };

  const runExport = async () => {
    if (!wargameId) return;
    setExportError(undefined);
    try {
      downloadJson(`wargame-${wargameId}.json`, await api.get("/api/staff/wargames/{wargame_id}/export/", { params: { wargame_id: wargameId } }));
    } catch (failed) {
      if (failed instanceof ApiError) setExportError(failed);
    }
  };

  const runDelete = async () => {
    if (!wargameId) return;
    setConfirming(false);
    setDeleting(true);
    setDeleteError(undefined);
    try {
      await api.delete("/api/staff/wargames/{wargame_id}/", { params: { wargame_id: wargameId } });
      release();
      onDeleted();
    } catch (failed) {
      setDeleteError(failed instanceof ApiError ? failed : new ApiError(0, [{ path: "", code: "network" }]));
    } finally {
      setDeleting(false);
    }
  };

  const doc = draft.document;
  const bad = (path: string) => Boolean(textUnder(errors, path));
  const imageOptions: Option[] = [{ value: "", label: t("common.none") }, ...(images.data ?? []).map((image) => ({ value: image.id, label: image.name }))];
  if (doc.image && !imageOptions.some((option) => option.value === doc.image)) imageOptions.push({ value: doc.image, label: doc.image });
  const portOptions: Option[] = SITE_PORTS.map((port) => ({ value: String(port), label: String(port) }));
  if (!SITE_PORTS.some((port) => port === doc.port)) portOptions.push({ value: String(doc.port), label: String(doc.port) });
  const others = listed.data ?? [];
  const domain = siteDomain(others);
  const site = stored.data?.site ?? (domain ? `${nextWargameId(others)}.${domain}` : "");
  const pathed = errors.map((error) => ({ path: wargameFieldName(error.path), text: errorLine(error) }));
  const canTry = wargameId !== null;
  const deleteText = deleteError?.has("in_use") ? t("staff.wargame.in_use") : deleteError ? errorText(deleteError) : undefined;

  return (
    <Stack gap="lg">
      <EditorCard>
        <EditorHead
          title={draft.wargame.name ? `${wargameId ?? ""} ${draft.wargame.name}`.trim() : t("staff.wargame.new_title")}
          actions={<>
            {wargameId && <Button onClick={() => void runExport()}>{t("staff.export")}</Button>}
            <Button tone="primary" busy={create.busy || update.busy} disabled={wargameId !== null && !unsaved} onClick={() => void runSave()}>{t("staff.save")}</Button>
          </>} />

        {stale && (
          <EditorStrip tone="danger" title={t("staff.wargame.stale")}
            action={<Button small onClick={() => { update.reset(); setErrors([]); stored.reload(); }}>{t("common.reload")}</Button>}>
            <Text>{t("staff.stale_now", { revision: String(stale.param("current_revision") ?? "") })}</Text>
          </EditorStrip>
        )}
        {exportError && <EditorStrip tone="danger" title={errorText(exportError)} />}
        {pathed.length > 0 && (
          <EditorStrip title={t("staff.save_errors_title")}>
            <ErrorList items={pathed} />
          </EditorStrip>
        )}
        {saved && !unsaved && <EditorStrip tone="ok" title={t("staff.saved")} />}

        <EditorSection ruled>
          <FormGrid>
            <Field wide label={t("staff.wargame.name")} error={textUnder(errors, "wargame.name")}>
              <Input value={draft.wargame.name} bad={bad("wargame.name")} onValue={(name) => changeWargame({ name })} />
            </Field>
            <Field wide label={t("staff.wargame.tech")} error={textUnder(errors, "wargame.lead")}>
              <Input value={draft.wargame.lead} bad={bad("wargame.lead")} onValue={(lead) => changeWargame({ lead })} />
            </Field>
            <Field wide label={t("staff.wargame.about")} error={textUnder(errors, "wargame.about")}>
              <TextArea rows={3} value={draft.wargame.about} bad={bad("wargame.about")} onValue={(about) => changeWargame({ about })} />
            </Field>
            <Field label={t("staff.wargame.image")} error={textUnder(errors, "document.image") ?? (images.error ? errorText(images.error) : undefined)}>
              <Select value={doc.image} options={imageOptions} bad={bad("document.image")} onValue={(image) => changeDocument({ image })} />
            </Field>
            <Field label={t("staff.wargame.port")} error={textUnder(errors, "document.port")}>
              <Select mono value={String(doc.port)} options={portOptions} bad={bad("document.port")} onValue={(port) => changeDocument({ port: Number(port) })} />
            </Field>
            <EditorGroup label={t("staff.wargame.site")} wide>
              <Text mono>{site}</Text>
            </EditorGroup>
            <EditorGroup label={t("staff.wargame.ids_rules")} wide>
              <CodeEditor value={doc.ids_rules} label={t("staff.wargame.ids_rules")} bad={bad("document.ids_rules")}
                onValue={(ids_rules) => changeDocument({ ids_rules })} />
              <FieldNote>{textUnder(errors, "document.ids_rules")}</FieldNote>
            </EditorGroup>
          </FormGrid>
        </EditorSection>

        <EditorSection ruled>
          <ObjectivesEditor objectives={doc.objectives} errors={errors}
            onObjectives={(objectives) => {
              const kept = new Set(objectives.map((one) => one.key));
              changeDocument({
                objectives,
                attack_requests: doc.attack_requests.map((entry) => (entry.objectives ? { ...entry, objectives: entry.objectives.filter((key) => kept.has(key)) } : entry)),
              });
            }} />
        </EditorSection>

        <EditorSection ruled>
          <WritingRangeLine wargameId={wargameId} writing={writing} />
          <RequestList kind="benign" document={doc} errors={errors} tries={writing.tries} trying={writing.trying} canTry={canTry}
            onEntries={(benign_requests) => changeDocument({ benign_requests })} onTry={(entry) => void writing.send("benign", entry)} />
          <RequestList kind="attack" document={doc} errors={errors} tries={writing.tries} trying={writing.trying} canTry={canTry}
            onEntries={(attack_requests) => changeDocument({ attack_requests })} onTry={(entry) => void writing.send("attack", entry)} />
        </EditorSection>

        <EditorSection ruled>
          <FormGrid>
            <MissionsEditor missions={doc.missions} errors={errors} label="staff.wargame.missions" at="document.missions"
              onMissions={(missions) => changeDocument({ missions })} />
          </FormGrid>
        </EditorSection>

        <EditorSection>
          <CheckPanel wargameId={wargameId} unsaved={unsaved} document={doc} checking={checking} />
          {wargameId && (
            <PublishRow ruled
              end={confirming
                ? <>
                  <Button small tone="danger" busy={deleting} onClick={() => void runDelete()}>{t("staff.delete_confirm")}</Button>
                  <Button small onClick={() => setConfirming(false)}>{t("common.cancel")}</Button>
                </>
                : <Button small busy={deleting} onClick={() => setConfirming(true)}>{t("staff.delete")}</Button>}
              note={deleteText}>
              {null}
            </PublishRow>
          )}
        </EditorSection>
      </EditorCard>
    </Stack>
  );
}

const JUDGE_OPTIONS: Option[] = JUDGES.map((judge) => ({ value: judge, label: tFor("staff.wargame.judge", judge) }));

function ObjectivesEditor({ objectives, errors, onObjectives }: { objectives: Objective[]; errors: ShownError[]; onObjectives: (objectives: Objective[]) => void }) {
  const set = (index: number, objective: Objective) => onObjectives(objectives.map((one, which) => (which === index ? objective : one)));
  return (
    <EditorGroup label={t("staff.wargame.objectives")} wide>
      <Stack gap="sm">
        {objectives.map((objective, index) => {
          const at = `document.objectives[${index}]`;
          const parameter = JUDGE_PARAMETER[objective.judge];
          const value = objective[parameter];
          return (
            <Stack key={objective.key} gap="sm">
              <div class="line-grid">
                <Input value={objective.name} aria-label={t("staff.wargame.objective_name")} placeholder={t("staff.wargame.objective_name")}
                  bad={Boolean(textUnder(errors, `${at}.name`))} onValue={(name) => set(index, { ...objective, name })} />
                <Select value={objective.judge} options={JUDGE_OPTIONS} label={t("staff.wargame.judge")}
                  onValue={(judge) => set(index, judgedAs(objective, judge as Judge))} />
                <ParameterInput key={parameter} objective={objective} value={value} bad={Boolean(textUnder(errors, `${at}.${parameter}`))}
                  onObjective={(changed) => set(index, changed)} />
                <Button small onClick={() => onObjectives(objectives.filter((_, which) => which !== index))}>{t("staff.remove")}</Button>
              </div>
              <FieldNote>{textUnder(errors, at)}</FieldNote>
            </Stack>
          );
        })}
        <span>
          <Button small icon="plus" onClick={() => onObjectives([...objectives, blankObjective(objectives)])}>{t("staff.wargame.objective_add")}</Button>
        </span>
        <FieldNote>{textUnder(errors.filter((error) => error.path === "document.objectives"), "document.objectives")}</FieldNote>
      </Stack>
    </EditorGroup>
  );
}

const PARAMETER_LABEL = {
  min_matched: "staff.wargame.min_matched",
  account: "staff.wargame.account",
  coverage: "staff.wargame.coverage",
  check: "staff.wargame.check_name",
} as const;

function numberOf(text: string): number | undefined {
  const number = Number(text);
  return text.trim() && !Number.isNaN(number) ? number : undefined;
}

function ParameterInput({ objective, value, bad, onObjective }: { objective: Objective; value: unknown; bad: boolean; onObjective: (objective: Objective) => void }) {
  const parameter = JUDGE_PARAMETER[objective.judge];
  const label = t(PARAMETER_LABEL[parameter]);
  const numeric = parameter === "min_matched" || parameter === "coverage";
  const stored = value === undefined ? "" : String(value);
  const [typed, setTyped] = useState(stored);
  useEffect(() => {
    if (numberOf(typed) !== value) setTyped(stored);
  }, [value]);
  return (
    <Input mono={!numeric} inputMode={numeric ? "decimal" : undefined} value={numeric ? typed : stored} aria-label={label} placeholder={label} bad={bad}
      onValue={(text) => {
        const { [parameter]: _old, ...rest } = objective;
        if (!numeric) return onObjective({ ...rest, [parameter]: text } as Objective);
        setTyped(text);
        const number = numberOf(text);
        onObjective(number === undefined ? (rest as Objective) : ({ ...rest, [parameter]: number } as Objective));
      }} />
  );
}

type Writing = ReturnType<typeof useWritingRange>;

function RangeState({ range }: { range: TryRange }) {
  const now = useServerNow(range.state !== "closed", ELAPSED_TICK_MS);
  const buildingFor = Math.max(0, Math.floor((now - Date.parse(range.opened)) / 1000));
  const minutesLeft = Math.max(0, Math.ceil((Date.parse(range.expires_at) - now) / 60_000));
  if (buildFailed(range)) return <Badge tone="danger">{t("staff.wargame.range.build_failed")}</Badge>;
  if (range.state === "closed") return <Text>{t("staff.wargame.range.closed")}</Text>;
  const state = range.state === "building"
    ? <Badge tone="warn">{t("staff.wargame.range.building", { elapsed: minutesSeconds(buildingFor) })}</Badge>
    : <Badge tone="ok">{t("staff.wargame.range.ready")}</Badge>;
  return <>
    {state}
    {range.outdated && <Badge tone="warn">{t("staff.wargame.range.outdated")}</Badge>}
    {range.state === "ready" && <Text>{t("staff.wargame.range.expires", { minutes: minutesLeft })}</Text>}
  </>;
}

function WritingRangeLine({ wargameId, writing }: { wargameId: string | null; writing: Writing }) {
  const open = rangeOpen(writing.range);
  const starting = writing.starting && !open;
  const startingFor = useSecondsWhile(starting);
  if (!wargameId) return <Text>{t("staff.wargame.save_first")}</Text>;
  const sending = writing.trying !== null;
  return (
    <Stack gap="sm">
      <div class="writing-range">
        {starting
          ? <Badge tone="warn">{t("staff.wargame.range.building", { elapsed: minutesSeconds(startingFor) })}</Badge>
          : writing.range && <RangeState range={writing.range} />}
        <span class="writing-range-end">
          {open && writing.range?.outdated && <Button small busy={writing.busy} disabled={sending} onClick={() => void writing.reopen()}>{t("staff.wargame.range_reopen")}</Button>}
          {open
            ? <Button small busy={writing.busy} disabled={sending} onClick={() => void writing.close()}>{t("staff.wargame.range_close")}</Button>
            : <Button small busy={writing.busy || starting} disabled={sending} onClick={() => void writing.open()}>{t("staff.wargame.range_open")}</Button>}
        </span>
      </div>
      {writing.error && <FieldNote>{errorText(writing.error)}</FieldNote>}
    </Stack>
  );
}

type Checking = ReturnType<typeof useWargameCheck>;

function CheckState({ checking }: { checking: Checking }) {
  const check = checking.check;
  const now = useServerNow(check?.state === "running", ELAPSED_TICK_MS);
  const runningFor = check?.started ? Math.max(0, Math.floor((now - Date.parse(check.started)) / 1000)) : 0;
  if (!check) return null;
  if (check.state === "running") return <Badge tone="warn">{t("staff.wargame.check_running", { elapsed: minutesSeconds(runningFor) })}</Badge>;
  const tone = check.check_state === "passed" ? "ok" : check.check_state === "failed" ? "danger" : "neutral";
  return <>
    <Text strong>{t("staff.wargame.version", { number: check.version })}</Text>
    <Badge tone={tone}>{tFor("staff.wargame.check_state", check.check_state)}</Badge>
  </>;
}

function CheckPanel({ wargameId, unsaved, document, checking }: { wargameId: string | null; unsaved: boolean; document: WargameDocument; checking: Checking }) {
  const lines = checking.check?.lines ?? [];
  const columns: Column<CheckLine>[] = [
    { key: "line", label: t("staff.wargame.check_col.line"), kind: "nowrap", cell: (line) => checkLineName(line) },
    { key: "subject", label: t("staff.wargame.check_col.subject"), kind: "wrap", cell: (line) => checkSubject(line, document) },
    { key: "passed", label: t("col.result"), kind: "nowrap", cell: (line) => <Text strong tone={line.passed ? "ok" : "danger"}>{t(line.passed ? "mark.yes" : "mark.no")}</Text> },
    { key: "detail", label: t("staff.wargame.check_col.detail"), kind: "break", cell: (line) => (line.note === "raw" ? <Text mono>{line.detail}</Text> : checkDetail(line, document)) },
  ];
  return (
    <EditorGroup label={t("staff.wargame.check")} wide>
      <Stack gap="sm">
        <div class="entry-actions">
          <Button tone="primary" small busy={checking.busy} disabled={!wargameId || unsaved || checking.check?.state === "running"}
            onClick={() => void checking.start()}>{t("staff.wargame.check")}</Button>
          <CheckState checking={checking} />
        </div>
        {checking.error && <FieldNote>{errorText(checking.error)}</FieldNote>}
        {lines.length > 0 && <Table columns={columns} rows={lines} rowKey={(line, index) => `${line.code}:${line.subject}:${index}`} variant="compact" />}
      </Stack>
    </EditorGroup>
  );
}
