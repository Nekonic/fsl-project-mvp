import type { ComponentChildren } from "preact";
import { useEffect, useRef, useState } from "preact/hooks";
import { api, ApiError } from "../../api/client";
import { useAction, useResource } from "../../api/hooks";
import { minutesSeconds } from "../../format";
import { ELAPSED_TICK_MS, useSecondsWhile } from "../../elapsed";
import { useServerNow } from "../../api/serverClock";
import { to } from "../../links";
import { askToLeave, moveTo, useLeaveGuard, usePlace } from "../../router";
import { errorLine, errorText, t, tFor, type ShownError, type StringKey } from "../../strings";
import {
  Badge, Button, CodeEditor, EditorCard, EditorFold, EditorGroup, EditorHead, EditorStrip, ErrorList, ErrorNotice, Field, FieldNote,
  Fields, FormGrid, Input, Loading, Select, Stack, TabPanel, Tabs, Text, TextArea, WithUnit, type Option,
} from "../../ui";
import { CheckPanel } from "./CheckPanel";
import { downloadJson, textUnder } from "./document";
import { MissionsEditor } from "./MissionsEditor";
import { QuickWargame } from "./QuickWargame";
import { RequestList } from "./WargameRequests";
import {
  blankObjective, blankWargame, builtWargame, DEFAULT_PORT, draftFromQuick, JUDGE_PARAMETER, JUDGES, judgedAs, nextWargameId, percentOf, shareOf, siteDomain,
  SITE_PORTS, wargameDraftOf, wargameFieldName, wargameFieldTab, type Judge, type Objective, type QuickFields, type TryRange, type WargameDocument, type WargameDraft,
} from "./wargameDocument";
import { problemsOf } from "./WargameList";
import { NEW, WARGAME_TABS, wargamePlace, type WargameTab } from "./wargamePlace";
import { buildFailed, rangeOpen, useWargameCheck, useWritingRange } from "./wargameRange";

export interface WargameEditorProps {
  wargameId: string | null;
  typed?: QuickFields;
  said?: StringKey | null;
  onSaved: (id: string) => void;
  onChanged: () => void;
  onDeleted: () => void;
  children?: ComponentChildren;
}

const HELD_APART = ["stale_revision"];
const DERIVED = "document.judge_files";

function shownOnScreen(error: ShownError): boolean {
  return !HELD_APART.includes(error.code) && error.path !== DERIVED && !error.path.startsWith(`${DERIVED}[`);
}

export function WargameEditor({ wargameId, typed, said: arrivedWith = null, onSaved, onChanged, onDeleted, children }: WargameEditorProps) {
  const stored = useResource("/api/staff/wargames/{wargame_id}/", wargameId ? { params: { wargame_id: wargameId } } : null);
  const listed = useResource("/api/staff/wargames/", { query: { include_deleted: true } });
  const images = useResource("/api/staff/images/", {});
  const place = usePlace();
  const { tab, problem } = wargamePlace(place);
  const onProblems = tab === "problems";
  const askedTab = !onProblems && place.search.has("tab");
  const [unfolded, setUnfolded] = useState(wargameId === null || askedTab);
  const [draft, setDraft] = useState<WargameDraft | null>(() => (wargameId !== null ? null : typed ? draftFromQuick(typed) : blankWargame()));
  const [baseline, setBaseline] = useState<string | null>(() => (wargameId !== null ? null : JSON.stringify(blankWargame())));
  const [loadedRevision, setLoadedRevision] = useState<number | null>(null);
  const [errors, setErrors] = useState<ShownError[]>([]);
  const [outcome, setOutcome] = useState<StringKey | ApiError | null>(arrivedWith);
  const [confirming, setConfirming] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [exportError, setExportError] = useState<ApiError | undefined>(undefined);
  const create = useAction("post", "/api/staff/wargames/");
  const update = useAction("put", "/api/staff/wargames/{wargame_id}/");
  const saveError = wargameId ? update.error : create.error;
  const writing = useWritingRange(wargameId);
  const wasMade = useRef(false);
  const byHand = useRef(false);
  if (unfolded || askedTab) byHand.current = true;
  const unpassed = !wasMade.current && stored.data?.document?.docker !== undefined && stored.data.passed_version === null;
  const problems = useResource("/api/staff/problems/", wargameId ? {} : null);
  const inTheMaking = unpassed && problemsOf(problems.data ?? [], stored.data!.id).length === 0;
  const quick = inTheMaking && problem === null && !byHand.current;
  const checking = useWargameCheck(wargameId, (state) => {
    if (!unsaved && !(quick && state === "passed")) stored.reload();
    onChanged();
  });
  const passedFirst = quick && checking.check?.state === "passed";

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
    if (!saveError) return;
    const refused = saveError.errors.filter(shownOnScreen);
    setErrors(refused);
    if (refused.some((error) => wargameFieldTab(error.path))) setUnfolded(true);
  }, [saveError]);
  useEffect(() => {
    if (askedTab) setUnfolded(true);
  }, [askedTab]);
  useEffect(() => {
    if (!passedFirst || !wargameId) return;
    moveTo(to.staffWargame(wargameId, { tab: "problems" }), true);
    stored.reload();
  }, [passedFirst, wargameId]);
  const unsaved = draft !== null && baseline !== null && JSON.stringify(draft) !== baseline;
  useLeaveGuard(unsaved ? t("staff.unsaved") : null, (place) => wargamePlace(place).wargame === (wargameId ?? NEW));

  if (!draft || (unpassed && !problems.data && !problems.error)) return stored.error ? <ErrorNotice error={stored.error} /> : <Loading>{t("common.loading")}</Loading>;

  const change = (patch: Partial<WargameDraft>) => {
    setDraft({ ...draft, ...patch });
    setOutcome((last) => (last instanceof ApiError ? last : null));
  };
  const changeWargame = (patch: Partial<WargameDraft["wargame"]>) => change({ wargame: { ...draft.wargame, ...patch } });
  const changeDocument = (patch: Partial<WargameDocument>) => change({ document: { ...draft.document, ...patch } });
  const stale = update.error?.has("stale_revision") ? update.error : undefined;
  const revision = stored.data?.revision;

  const runSave = async () => {
    const body = builtWargame(draft, stored.data?.document);
    setOutcome(null);
    setExportError(undefined);
    const said = wargameId && revision !== undefined
      ? await update.run({ params: { wargame_id: wargameId }, body: { ...body, base_revision: revision } })
      : await create.run({ body });
    if (!said) return;
    setErrors([]);
    setOutcome("staff.saved");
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
    if (!askToLeave(to.staffWargames())) return;
    setDeleting(true);
    setOutcome(null);
    try {
      await api.delete("/api/staff/wargames/{wargame_id}/", { params: { wargame_id: wargameId } });
      onDeleted();
    } catch (failed) {
      setOutcome(failed instanceof ApiError ? failed : new ApiError(0, [{ path: "", code: "network" }]));
    } finally {
      setDeleting(false);
    }
  };

  const readAgain = () => {
    if (unsaved && !window.confirm(t("staff.unsaved"))) return;
    update.reset();
    setErrors([]);
    stored.reload();
  };

  const doc = draft.document;
  const bad = (path: string) => Boolean(textUnder(errors, path));
  const imageOptions: Option[] = [{ value: "", label: t("common.none") }, ...(images.data ?? []).map((image) => ({ value: image.id, label: image.name }))];
  if (doc.image && !imageOptions.some((option) => option.value === doc.image)) imageOptions.push({ value: doc.image, label: doc.image });
  const portOptions: Option[] = (doc.docker === undefined ? SITE_PORTS : [DEFAULT_PORT]).map((port) => ({ value: String(port), label: String(port) }));
  if (!portOptions.some((option) => option.value === String(doc.port))) portOptions.push({ value: String(doc.port), label: String(doc.port) });
  const others = listed.data ?? [];
  const domain = siteDomain(others);
  const site = stored.data?.site ?? (domain ? `${nextWargameId(others)}.${domain}` : "");
  const tabs = WARGAME_TABS.filter((one) => one !== "problems" || children);
  const tabLabel = (one: WargameTab) => tFor("staff.wargame.tab", one);
  const tabHref = (one: WargameTab) => to.staffWargame(wargameId ?? NEW, { tab: one, problem });
  const errorsIn = (one: WargameTab) => errors.filter((error) => wargameFieldTab(error.path) === one).length;
  const pathed = errors.map((error) => {
    const holds = wargameFieldTab(error.path);
    return { path: wargameFieldName(error.path), text: errorLine(error), href: holds === undefined ? undefined : tabHref(holds ?? "site") };
  });
  const saving = create.busy || update.busy;
  const canTry = wargameId !== null;
  const deleteText = outcome instanceof ApiError ? (outcome.has("in_use") ? t("staff.wargame.in_use") : errorText(outcome)) : undefined;
  const problemsHeld = wargameId ? problemsOf(problems.data ?? [], wargameId).length : 0;
  const confirmDelete = <>
    <Button tone="danger" disabled={!problems.data || Boolean(problems.error)} onClick={() => void runDelete()}>{t("staff.delete_confirm")}</Button>
    <Button onClick={() => setConfirming(false)}>{t("common.cancel")}</Button>
  </>;
  const askDelete = <Button busy={deleting} onClick={() => {
    problems.reload();
    setConfirming(true);
  }}>{t("staff.delete")}</Button>;

  if (quick) {
    return (
      <QuickWargame fields={{ name: draft.wargame.name, docker: String(doc.docker ?? "") }}
        onFields={({ name, docker }) => setDraft((was) => was && { wargame: { ...was.wargame, name }, document: { ...was.document, docker } })}
        stored={stored.data} checking={checking} checkHref={tabHref("check")} refusal={confirming && problems.error ? errorText(problems.error) : deleteText}
        onWritten={(now) => {
          stored.setData(now);
          setOutcome(null);
          onChanged();
        }}
        byHand={<Button onClick={() => setUnfolded(true)}>{t("staff.quick.by_hand")}</Button>}>
        {confirming ? confirmDelete : askDelete}
      </QuickWargame>
    );
  }
  if (!inTheMaking) wasMade.current = true;

  return (
    <Stack>
      <EditorCard>
        <EditorHead
          title={`${wargameId ?? ""} ${draft.wargame.name}`.trim() || t("staff.wargame.new_title")}
          actions={confirming && !onProblems ? confirmDelete : <>
            {wargameId && !onProblems && unfolded && <Button onClick={() => void runExport()}>{t("staff.export")}</Button>}
            {wargameId && !onProblems && askDelete}
            {(!onProblems || unsaved) && <Button tone="primary" busy={saving} disabled={wargameId !== null && !unsaved} onClick={() => void runSave()}>{t("staff.save")}</Button>}
          </>} />

        {confirming && !onProblems && problemsHeld > 0 && <EditorStrip tone="danger" title={t("staff.wargame.delete_problems", { count: problemsHeld })} />}
        {confirming && !onProblems && problems.error && (
          <EditorStrip tone="danger" title={errorText(problems.error)}
            action={<Button small onClick={() => problems.reload()}>{t("common.reload")}</Button>} />
        )}
        {stored.error && (
          <EditorStrip tone="danger" title={errorText(stored.error)}
            action={<Button small onClick={() => stored.reload()}>{t("common.reload")}</Button>} />
        )}
        {stale && (
          <EditorStrip tone="danger" title={t("staff.wargame.stale")}
            action={<Button small onClick={readAgain}>{t("common.reload")}</Button>}>
            <Text>{t("staff.stale_now", { revision: String(stale.param("current_revision") ?? "") })}</Text>
          </EditorStrip>
        )}
        {exportError && <EditorStrip tone="danger" title={errorText(exportError)} />}
        {deleteText && <EditorStrip tone="danger" title={deleteText} />}
        {pathed.length > 0 && (
          <EditorStrip title={t("staff.save_errors_title")}>
            <ErrorList items={pathed} />
          </EditorStrip>
        )}
        {typeof outcome === "string" && !unsaved && !onProblems && <EditorStrip tone="ok" title={t(outcome)} />}

        <Fields disabled={saving}>
          <section class="editor-section is-ruled" hidden={onProblems}>
            <Field label={t("staff.wargame.name")} error={textUnder(errors, "wargame.name")}>
              <Input value={draft.wargame.name} bad={bad("wargame.name")} onValue={(name) => changeWargame({ name })} />
            </Field>
            {doc.docker !== undefined && (
              <Field label={t("staff.quick.docker")} error={textUnder(errors, "document.docker")}>
                <Input mono value={doc.docker} bad={bad("document.docker")} autoCapitalize="off" spellcheck={false} onValue={(docker) => changeDocument({ docker })} />
              </Field>
            )}
            <Field label={t("staff.wargame.about")} error={textUnder(errors, "wargame.about")}>
              <TextArea rows={3} value={draft.wargame.about} bad={bad("wargame.about")} onValue={(about) => changeWargame({ about })} />
            </Field>
          </section>
        </Fields>

        <EditorFold title={t("staff.quick.by_hand")} open={unfolded} onOpen={setUnfolded}>
          <Tabs label={t("col.wargame")} value={tab} items={tabs.map((one) => ({
            id: one, label: tabLabel(one), href: tabHref(one), note: errorsIn(one) ? t("staff.wargame.tab_errors", { count: errorsIn(one) }) : undefined,
          }))} />

          <Fields disabled={saving}>
            <TabPanel shown={tab === "site"} label={tabLabel("site")}>
              <FormGrid>
                <Field wide label={t("staff.wargame.tech")} error={textUnder(errors, "wargame.lead")}>
                  <Input value={draft.wargame.lead} bad={bad("wargame.lead")} onValue={(lead) => changeWargame({ lead })} />
                </Field>
                {doc.docker === undefined && (
                  <Field label={t("staff.wargame.image")} error={textUnder(errors, "document.image") ?? (images.error ? errorText(images.error) : undefined)}>
                    <Select value={doc.image} options={imageOptions} bad={bad("document.image")} onValue={(image) => changeDocument({ image })} />
                  </Field>
                )}
                <Field label={t("staff.wargame.port")} error={textUnder(errors, "document.port")}>
                  <Select mono value={String(doc.port)} options={portOptions} bad={bad("document.port")} onValue={(port) => changeDocument({ port: Number(port) })} />
                </Field>
                <EditorGroup label={t("staff.wargame.site")} wide>
                  <Text mono>{site}</Text>
                </EditorGroup>
              </FormGrid>
            </TabPanel>

            <TabPanel shown={tab === "objectives"} label={tabLabel("objectives")}>
              <ObjectivesEditor objectives={doc.objectives} errors={errors}
                onObjectives={(objectives) => {
                  const kept = new Set(objectives.map((one) => one.key));
                  changeDocument({
                    objectives,
                    attack_requests: doc.attack_requests.map((entry) => (entry.objectives ? { ...entry, objectives: entry.objectives.filter((key) => kept.has(key)) } : entry)),
                  });
                }} />
            </TabPanel>

            <TabPanel shown={tab === "requests"} label={tabLabel("requests")}>
              <WritingRangeLine wargameId={wargameId} writing={writing} />
              <RequestList kind="benign" document={doc} errors={errors} tries={writing.tries} trying={writing.trying} canTry={canTry}
                onEntries={(benign_requests) => changeDocument({ benign_requests })} onTry={(entry) => void writing.send("benign", entry)} />
              <RequestList kind="attack" document={doc} errors={errors} tries={writing.tries} trying={writing.trying} canTry={canTry}
                onEntries={(attack_requests) => changeDocument({ attack_requests })} onTry={(entry) => void writing.send("attack", entry)} />
            </TabPanel>

            <TabPanel shown={tab === "ids"} label={tabLabel("ids")}>
              <EditorGroup label={t("staff.wargame.ids_rules")}>
                <CodeEditor minLines={12} value={doc.ids_rules} label={t("staff.wargame.ids_rules")} bad={bad("document.ids_rules")}
                  onValue={(ids_rules) => changeDocument({ ids_rules })} />
                <FieldNote>{textUnder(errors, "document.ids_rules")}</FieldNote>
              </EditorGroup>
            </TabPanel>

            <TabPanel shown={tab === "missions"} label={tabLabel("missions")}>
              <FormGrid>
                <MissionsEditor missions={doc.missions} errors={errors} label="staff.wargame.missions" at="document.missions"
                  onMissions={(missions) => changeDocument({ missions })} />
              </FormGrid>
            </TabPanel>

            <TabPanel shown={tab === "check"} label={tabLabel("check")}>
              {wargameId === null && <Text>{t("staff.wargame.save_first")}</Text>}
              <CheckPanel wargameId={wargameId} neverPassed={stored.data?.passed_version === null} unsaved={unsaved} document={doc} checking={checking} />
            </TabPanel>
          </Fields>
        </EditorFold>
      </EditorCard>
      {children && (onProblems || problem !== null) && <div hidden={!onProblems}>{children}</div>}
    </Stack>
  );
}

const JUDGE_OPTIONS: Option[] = JUDGES.map((judge) => ({ value: judge, label: tFor("staff.wargame.judge", judge) }));

function ObjectivesEditor({ objectives, errors, onObjectives }: { objectives: Objective[]; errors: ShownError[]; onObjectives: (objectives: Objective[]) => void }) {
  const set = (index: number, objective: Objective) => onObjectives(objectives.map((one, which) => (which === index ? objective : one)));
  return (
    <Stack>
      {objectives.map((objective, index) => {
        const at = `document.objectives[${index}]`;
        const parameter = JUDGE_PARAMETER[objective.judge];
        const value = objective[parameter];
        return (
          <Stack key={objective.key} gap="sm">
            <div class="line-grid">
              <Field label={t("staff.wargame.objective_name")}>
                <Input value={objective.name} bad={Boolean(textUnder(errors, `${at}.name`))} onValue={(name) => set(index, { ...objective, name })} />
              </Field>
              <Field label={t("staff.wargame.judge")}>
                <Select value={objective.judge} options={JUDGE_OPTIONS} onValue={(judge) => set(index, judgedAs(objective, judge as Judge))} />
              </Field>
              <Field label={t(PARAMETER_LABEL[parameter])}>
                <ParameterInput key={parameter} objective={objective} value={value} bad={Boolean(textUnder(errors, `${at}.${parameter}`))}
                  onObjective={(changed) => set(index, changed)} />
              </Field>
              <Button small onClick={() => onObjectives(objectives.filter((_, which) => which !== index))}>{t("staff.remove")}</Button>
            </div>
            <Text small>{tFor("staff.wargame.judge_note", objective.judge, { count: objective.min_matched ?? 1, percent: percentOf(objective.coverage ?? 1) })}</Text>
            <FieldNote>{textUnder(errors, at)}</FieldNote>
          </Stack>
        );
      })}
      <span>
        <Button small icon="plus" onClick={() => onObjectives([...objectives, blankObjective(objectives)])}>{t("staff.wargame.objective_add")}</Button>
      </span>
      <FieldNote>{textUnder(errors.filter((error) => error.path === "document.objectives"), "document.objectives")}</FieldNote>
    </Stack>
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
  const inPercent = parameter === "coverage";
  const numeric = inPercent || parameter === "min_matched";
  const stored = value === undefined ? "" : String(inPercent ? percentOf(Number(value)) : value);
  const read = (text: string) => {
    const number = numberOf(text);
    return inPercent && number !== undefined ? shareOf(number) : number;
  };
  const [typed, setTyped] = useState(stored);
  useEffect(() => {
    if (read(typed) !== value) setTyped(stored);
  }, [value]);
  const input = (
    <Input mono={!numeric} inputMode={numeric ? "decimal" : undefined} value={numeric ? typed : stored} bad={bad}
      onValue={(text) => {
        const { [parameter]: _old, ...rest } = objective;
        if (!numeric) return onObjective({ ...rest, [parameter]: text } as Objective);
        setTyped(text);
        const number = read(text);
        onObjective(number === undefined ? (rest as Objective) : ({ ...rest, [parameter]: number } as Objective));
      }} />
  );
  return inPercent ? <WithUnit unit="%">{input}</WithUnit> : input;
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
    <EditorGroup label={t("staff.wargame.try")}>
      <div class="entry-actions">
        {starting
          ? <Badge tone="warn">{t("staff.wargame.range.building", { elapsed: minutesSeconds(startingFor) })}</Badge>
          : writing.range && <RangeState range={writing.range} />}
        {open && writing.range?.outdated && <Button small busy={writing.busy} disabled={sending} onClick={() => void writing.reopen()}>{t("staff.wargame.range_reopen")}</Button>}
        {open
          ? <Button small busy={writing.busy} disabled={sending} onClick={() => void writing.close()}>{t("staff.wargame.range_close")}</Button>
          : <Button small busy={writing.busy || starting} disabled={sending} onClick={() => void writing.open()}>{t("staff.wargame.range_open")}</Button>}
      </div>
      {writing.error && <FieldNote>{errorText(writing.error)}</FieldNote>}
    </EditorGroup>
  );
}
