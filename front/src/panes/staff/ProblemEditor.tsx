import { useEffect, useState } from "preact/hooks";
import { api, ApiError, openAllocation } from "../../api/client";
import { useSecondsWhile } from "../../elapsed";
import { to } from "../../links";
import { onceFree, useLeaving } from "../../onceFree";
import { useAction, useResource, useSession } from "../../api/hooks";
import { errorLine, errorText, t, tFor, type ShownError, type StringKey } from "../../strings";
import { Button, Checkbox, ErrorList, ErrorNotice, Field, FieldNote, Fields, FormGrid, Input, Loading, Stack, Text, TextArea, type Option, Chips, EditorCard, EditorGroup, EditorHead, EditorSection, EditorStrip, WithUnit } from "../../ui";
import { askToLeave, moveTo, navigate, useLeaveGuard, wouldAsk } from "../../router";
import { MissionsEditor } from "./MissionsEditor";
import { StartPosture } from "./StartPosture";
import { blankDraft, botStepLabel, built, downloadJson, draftOf, fieldName, minutesOf, sameDraft, seatsAttack, secondsOf, SIDES, textUnder, type Draft, type ProblemSide } from "./document";
import { NEW, wargamePlace } from "./wargamePlace";

export interface ProblemEditorProps {
  wargameId: string;
  problemId: number | null;
  said?: StringKey | null;
  onSaved: (id: number) => void;
  onDeleted: () => void;
}

const SIDE_OPTIONS: Option[] = SIDES.map((side) => ({ value: side, label: tFor("side", side) }));
const NOT_CHECKED = "wargame_not_checked";
const HELD_APART = ["stale_revision", "in_use", NOT_CHECKED];

export function ProblemEditor({ wargameId, problemId, said: arrivedWith = null, onSaved, onDeleted }: ProblemEditorProps) {
  const username = useSession().me?.user;
  const stored = useResource("/api/staff/problems/{problem_id}/", problemId ? { params: { problem_id: problemId } } : null);
  const wargames = useResource("/api/staff/wargames/", {});
  const steps = useResource("/api/bot-steps/", {});
  const [draft, setDraft] = useState<Draft | null>(null);
  const [baseline, setBaseline] = useState<Draft | null>(null);
  const [errors, setErrors] = useState<ShownError[]>([]);
  const [outcome, setOutcome] = useState<StringKey | ApiError | null>(arrivedWith);
  const [publishing, setPublishing] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [exportError, setExportError] = useState<ApiError | undefined>(undefined);
  const create = useAction("post", "/api/staff/problems/");
  const update = useAction("put", "/api/staff/problems/{problem_id}/");
  const [deleting, setDeleting] = useState(false);
  const [playing, setPlaying] = useState(false);
  const [awaitingRange, setAwaitingRange] = useState(false);
  const waitedFor = useSecondsWhile(awaitingRange);
  const leaving = useLeaving();
  const [playError, setPlayError] = useState<ApiError | undefined>(undefined);
  const saveError = problemId ? update.error : create.error;

  useEffect(() => {
    if (!stored.data) return;
    const loaded = draftOf(stored.data);
    setDraft(loaded);
    setBaseline(loaded);
  }, [stored.data]);
  useEffect(() => {
    if (!saveError) return;
    setErrors(saveError.errors.filter((error) => !HELD_APART.includes(error.code)));
  }, [saveError]);
  useEffect(() => {
    if (problemId !== null || draft !== null || !steps.data) return;
    const blank = blankDraft(wargameId, steps.data.map((step) => step.id));
    setDraft(blank);
    setBaseline(blank);
  }, [problemId, draft, wargameId, steps.data]);
  const unsaved = draft !== null && baseline !== null && !sameDraft(draft, baseline);
  useLeaveGuard(unsaved ? t("staff.unsaved") : null, (place) => {
    const at = wargamePlace(place);
    return at.wargame === wargameId && at.problem === (problemId ?? NEW);
  });

  if (problemId !== null && stored.error) return <ErrorNotice error={stored.error} />;
  if (problemId === null && steps.error) return <ErrorNotice error={steps.error} />;
  if (stored.data && stored.data.problem.wargame !== wargameId) return <ErrorNotice error={{ errors: [{ path: "", code: "not_found" }] }} />;
  if (!draft) return <Loading>{t("common.loading")}</Loading>;

  const revision = stored.data?.problem.revision;
  const change = (patch: Partial<Draft>) => {
    setDraft({ ...draft, ...patch });
    setOutcome((last) => (last instanceof ApiError ? last : null));
  };
  const changeProblem = (patch: Partial<Draft["problem"]>) => change({ problem: { ...draft.problem, ...patch } });
  const stale = update.error?.errors.some((error) => error.code === "stale_revision") ? update.error : undefined;

  const runSave = async (published: boolean) => {
    const asked = { ...draft, problem: { ...draft.problem, published } };
    const body = built(asked);
    setPublishing(published !== draft.problem.published);
    setOutcome(null);
    setPlayError(undefined);
    setExportError(undefined);
    const said = problemId && revision !== undefined
      ? await update.run({ params: { problem_id: problemId }, body: { ...body, base_revision: revision } })
      : await create.run({ body });
    if (!said) return;
    setErrors([]);
    setOutcome("staff.saved");
    setBaseline(asked);
    if (problemId) stored.setData(said);
    onSaved(said.problem.id);
  };

  const runExport = async () => {
    if (!problemId) return;
    setExportError(undefined);
    try {
      downloadJson(`problem-${problemId}.json`, await api.get("/api/staff/problems/{problem_id}/export/", { params: { problem_id: problemId } }));
    } catch (failed) {
      if (failed instanceof ApiError) setExportError(failed);
    }
  };

  const runPlay = async () => {
    const asked = wouldAsk(to.home());
    if (!problemId || !askToLeave(to.home())) return;
    setPlaying(true);
    setPlayError(undefined);
    try {
      const wargame = draft.problem.wargame;
      const held = (await api.get("/api/allocations/", {})).find((one) => one.wargame === wargame && one.closed === null);
      const allocation = held?.allocation ?? (await onceFree(() => openAllocation(wargame, { signal: leaving }), leaving, () => setAwaitingRange(true))).allocation;
      if (leaving.aborted) return;
      const mine = draft.problem.side === "attack" ? { matchup: "atk_vs_bot", attack: username } : { matchup: "def_vs_bot", defence: username };
      (asked ? moveTo : navigate)(to.allocation(allocation, { problem: problemId, ...mine }));
    } catch (failed) {
      setPlayError(failed instanceof ApiError ? failed : new ApiError(0, [{ path: "", code: "network" }]));
    } finally {
      setAwaitingRange(false);
      setPlaying(false);
    }
  };

  const runDelete = async () => {
    if (!problemId) return;
    setConfirming(false);
    setDeleting(true);
    setOutcome(null);
    try {
      await api.delete("/api/staff/problems/{problem_id}/", { params: { problem_id: problemId } });
      onDeleted();
    } catch (failed) {
      setOutcome(failed instanceof ApiError ? failed : new ApiError(0, [{ path: "", code: "network" }]));
    } finally {
      setDeleting(false);
    }
  };

  const pathed = errors.map((error) => ({ path: fieldName(error.path), text: errorLine(error) }));
  const changeRound = (patch: Partial<Draft["round"]>) => change({ round: { ...draft.round, ...patch } });
  const chosenSteps = draft.round.bot_steps ?? [];
  const stepOptions: Option[] = (steps.data ?? []).map((step) => ({ value: step.id, label: tFor("bot_step", step.id) }));
  for (const step of chosenSteps) if (!stepOptions.some((option) => option.value === step)) stepOptions.push({ value: step, label: step });
  const toggleStep = (step: string, checked: boolean) => changeRound({
    bot_steps: stepOptions.map((option) => option.value).filter((value) => value === step ? checked : chosenSteps.includes(value)),
  });
  const bad = (path: string) => Boolean(textUnder(errors, path));

  const { published } = draft.problem;
  const wargame = wargames.data?.find((one) => one.id === wargameId);
  const refusedUnchecked = [saveError, playError].some((error) => error?.has(NOT_CHECKED)) && !wargame?.passed_version;
  const saving = create.busy || update.busy;
  const ownPosture = () => {
    const edited = baseline !== null && !sameDraft({ ...baseline, start_posture: draft.start_posture }, baseline);
    if (!edited || window.confirm(t("staff.unsaved"))) change({ start_posture: null });
  };
  const readAgain = () => {
    if (unsaved && !window.confirm(t("staff.unsaved"))) return;
    update.reset();
    setErrors([]);
    stored.reload();
  };

  return (
    <Stack gap="lg">
      <EditorCard>
        <EditorHead
          title={draft.problem.title || (stored.data?.problem.title ?? t("staff.problem.new_title"))}
          state={problemId && !published && <Text tone="warn">{t("staff.unpublished")}</Text>}
          actions={confirming ? <>
            <Button tone="danger" onClick={() => void runDelete()}>{t("staff.delete_confirm")}</Button>
            <Button onClick={() => setConfirming(false)}>{t("common.cancel")}</Button>
          </> : <>
            {problemId && <Button busy={playing} disabled={unsaved} onClick={() => void runPlay()}>{t("staff.problem.try_it")}</Button>}
            {problemId && <Button onClick={() => void runExport()}>{t("staff.export")}</Button>}
            {problemId && <Button busy={deleting} onClick={() => setConfirming(true)}>{t("staff.delete")}</Button>}
            <Button busy={saving && publishing} disabled={saving} onClick={() => void runSave(!published)}>{published ? t("staff.unpublish") : t("staff.publish")}</Button>
            <Button tone="primary" busy={saving && !publishing} disabled={saving || (problemId !== null && !unsaved)} onClick={() => void runSave(published)}>{t("staff.save")}</Button>
          </>} />

        {stale && (
          <EditorStrip tone="danger" title={errorText(stale)}
            action={<Button small onClick={readAgain}>{t("common.reload")}</Button>}>
            <Text>{t("staff.stale_now", { revision: String(stale.param("current_revision") ?? "") })}</Text>
          </EditorStrip>
        )}
        {exportError && <EditorStrip tone="danger" title={errorText(exportError)} />}
        {outcome instanceof ApiError && <EditorStrip tone="danger" title={errorText(outcome)} />}
        {awaitingRange && <Loading>{t("home.range_wait", { seconds: waitedFor })}</Loading>}
        {playError && !playError.has(NOT_CHECKED) && <EditorStrip tone="danger" title={errorText(playError)} />}
        {refusedUnchecked && (
          <EditorStrip tone="danger" title={t("staff.problem.wargame_not_checked", { wargame: `${wargameId} ${wargame?.name ?? ""}`.trim() })}
            action={<Button small href={to.staffWargame(wargameId, { tab: "check", problem: problemId ?? NEW })}>{t("staff.problem.open_check")}</Button>} />
        )}
        {pathed.length > 0 && (
          <EditorStrip title={t("staff.save_errors_title")}>
            <ErrorList items={pathed} />
          </EditorStrip>
        )}
        {typeof outcome === "string" && !unsaved && <EditorStrip tone="ok" title={t(outcome)} />}

        <Fields disabled={saving}>
          <EditorSection ruled>
            <FormGrid>
              <EditorGroup label={t("staff.problem.side")}>
                <Chips value={draft.problem.side} options={SIDE_OPTIONS} label={t("staff.problem.side")}
                  onValue={(side) => changeProblem({ side: side as ProblemSide })} />
              </EditorGroup>
              <EditorGroup label={t(botStepLabel(draft.problem.side))}>
                <div class="chips">
                  {stepOptions.map((option) => (
                    <Checkbox key={option.value} label={option.label} checked={chosenSteps.includes(option.value)}
                      onChecked={(checked) => toggleStep(option.value, checked)} />
                  ))}
                </div>
                <FieldNote>{textUnder(errors, "round.bot_steps")}</FieldNote>
              </EditorGroup>
              <Field label={t("staff.round.time_limit")} error={textUnder(errors, "round.time_limit_s")}>
                <WithUnit unit={t("staff.minutes")}>
                  <MinutesInput seconds={draft.round.time_limit_s} bad={bad("round.time_limit_s")}
                    onSeconds={(time_limit_s) => changeRound({ time_limit_s })} />
                </WithUnit>
              </Field>
              <Field wide label={t("staff.problem.title")} error={textUnder(errors, "problem.title")}>
                <Input value={draft.problem.title} bad={bad("problem.title")} onValue={(title) => changeProblem({ title })} />
              </Field>
              <Field wide label={t("staff.problem.summary")} error={textUnder(errors, "problem.summary")}>
                <TextArea rows={3} value={draft.problem.summary} bad={bad("problem.summary")} onValue={(summary) => changeProblem({ summary })} />
              </Field>
              <Field wide label={t("staff.problem.body")} error={textUnder(errors, "problem.body")}>
                <TextArea rows={10} value={draft.problem.body} bad={bad("problem.body")} onValue={(body) => changeProblem({ body })} />
              </Field>
            </FormGrid>
          </EditorSection>

          <StartPosture posture={draft.start_posture} wargame={wargame} unread={wargames.error} errors={errors} ruled={seatsAttack(draft.problem.side)}
            onEdit={() => change({ start_posture: { suricata_rules: null, waf_files: {} } })}
            onPosture={(start_posture) => change({ start_posture })} onOwn={ownPosture} />

          {seatsAttack(draft.problem.side) && (
            <EditorSection>
              <FormGrid>
                <MissionsEditor missions={draft.round.missions ?? []} errors={errors} onMissions={(missions) => changeRound({ missions })} />
              </FormGrid>
            </EditorSection>
          )}
        </Fields>
      </EditorCard>
    </Stack>
  );
}

interface MinutesInputProps {
  seconds: number | null | undefined;
  bad: boolean;
  onSeconds: (seconds: number | null) => void;
}

function MinutesInput({ seconds, bad, onSeconds }: MinutesInputProps) {
  const [typed, setTyped] = useState(() => minutesOf(seconds));
  useEffect(() => {
    if (secondsOf(typed) !== (seconds ?? null)) setTyped(minutesOf(seconds));
  }, [seconds]);
  return (
    <Input mono inputMode="decimal" value={typed} bad={bad}
      onValue={(text) => { setTyped(text); onSeconds(secondsOf(text)); }} />
  );
}
