import { useEffect, useState } from "preact/hooks";
import { api, ApiError, openAllocation } from "../../api/client";
import { to } from "../../links";
import { useAction, useResource } from "../../api/hooks";
import { errorLine, errorText, t, tFor, type ShownError } from "../../strings";
import { Button, Checkbox, ErrorList, ErrorNotice, Field, FieldNote, FormGrid, Input, Loading, Notice, Select, Stack, Switch, Text, TextArea, type Option, Chips, EditorCard, EditorGroup, EditorHead, EditorSection, EditorStrip, PublishRow, WithUnit } from "../../ui";
import { rememberWargames, wargameName } from "../../wargame";
import { navigate, useLeaveGuard } from "../../router";
import { leftByAcceptance } from "./PostureList";
import { MissionsEditor } from "./MissionsEditor";
import { blankDraft, botStepLabel, built, downloadJson, draftOf, fieldName, minutesOf, postureInline, seatsAttack, secondsOf, SIDES, textUnder, type Draft, type ProblemSide } from "./document";

export interface ProblemEditorProps {
  problemId: number | null;
  onSaved: (id: number) => void;
  onDeleted: () => void;
}

const SIDE_OPTIONS: Option[] = SIDES.map((side) => ({ value: side, label: side === "both" ? t("staff.problem.seat_both") : tFor("side", side) }));
const HELD_APART = ["stale_revision", "in_use"];

export function ProblemEditor({ problemId, onSaved, onDeleted }: ProblemEditorProps) {
  const stored = useResource("/api/staff/problems/{problem_id}/", problemId ? { params: { problem_id: problemId } } : null);
  const wargameList = useResource("/api/staff/wargames/", {});
  const listedWargames = wargameList.data ?? [];
  rememberWargames(listedWargames);
  const wargames = listedWargames.filter((wargame) => wargame.passed_version !== null);
  const postures = useResource("/api/staff/postures/", {});
  const steps = useResource("/api/bot-steps/", {});
  const [draft, setDraft] = useState<Draft | null>(null);
  const [baseline, setBaseline] = useState<string | null>(null);
  const [errors, setErrors] = useState<ShownError[]>([]);
  const [saved, setSaved] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [exportError, setExportError] = useState<ApiError | undefined>(undefined);
  const create = useAction("post", "/api/staff/problems/");
  const update = useAction("put", "/api/staff/problems/{problem_id}/");
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<ApiError | undefined>(undefined);
  const [playing, setPlaying] = useState(false);
  const [playError, setPlayError] = useState<ApiError | undefined>(undefined);
  const saveError = problemId ? update.error : create.error;

  useEffect(() => {
    if (!stored.data) return;
    const loaded = draftOf(stored.data);
    setDraft(loaded);
    setBaseline(JSON.stringify(loaded));
  }, [stored.data]);
  useEffect(() => {
    if (!saveError) return;
    setErrors(saveError.errors.filter((error) => !HELD_APART.includes(error.code)));
  }, [saveError]);
  useEffect(() => {
    if (problemId !== null || draft !== null || !wargames.length || !steps.data) return;
    const blank = blankDraft(wargames[0]?.id ?? "", steps.data.map((step) => step.id));
    setDraft(blank);
    setBaseline(JSON.stringify(blank));
  }, [problemId, draft, wargames, steps.data]);
  const unsaved = draft !== null && baseline !== null && JSON.stringify(draft) !== baseline;
  const release = useLeaveGuard(unsaved ? t("staff.unsaved") : null);

  if (problemId !== null && stored.error) return <ErrorNotice error={stored.error} />;
  if (problemId === null && wargameList.error) return <ErrorNotice error={wargameList.error} />;
  if (problemId === null && wargameList.data && !wargames.length) {
    return <Notice title={t("staff.problem.no_checked_wargame")} action={<Button small href={to.staffWargames()}>{t("nav.staff.wargames")}</Button>} />;
  }
  if (!draft) return <Loading>{t("common.loading")}</Loading>;

  const revision = stored.data?.problem.revision;
  const change = (patch: Partial<Draft>) => {
    setDraft({ ...draft, ...patch });
    setSaved(false);
  };
  const changeProblem = (patch: Partial<Draft["problem"]>) => change({ problem: { ...draft.problem, ...patch } });
  const stale = update.error?.errors.some((error) => error.code === "stale_revision" && error.path !== "start_posture") ? update.error : undefined;
  const postureStale = saveError?.errors.some((error) => error.code === "stale_revision" && error.path === "start_posture");

  const reloadPosture = async () => {
    const listed = await api.get("/api/staff/postures/", {});
    postures.setData(listed);
    const fresh = listed.find((posture) => posture.wargame === draft.problem.wargame && posture.name === draft.start_posture?.name);
    update.reset();
    create.reset();
    setErrors([]);
    change({ start_posture: fresh ? postureInline(fresh) : null });
  };

  const runSave = async () => {
    const body = built(draft);
    const said = problemId && revision !== undefined
      ? await update.run({ params: { problem_id: problemId }, body: { ...body, base_revision: revision } })
      : await create.run({ body });
    if (!said) return;
    setErrors([]);
    setSaved(true);
    release();
    setBaseline(JSON.stringify(draft));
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
    if (!problemId) return;
    setPlaying(true);
    setPlayError(undefined);
    try {
      const wargame = draft.problem.wargame;
      const held = (await api.get("/api/allocations/", {})).find((one) => one.wargame === wargame && one.closed === null);
      const allocation = held?.allocation ?? (await openAllocation(wargame)).allocation;
      navigate(to.allocation(allocation, { problem: problemId }));
    } catch (failed) {
      setPlayError(failed instanceof ApiError ? failed : new ApiError(0, [{ path: "", code: "network" }]));
    } finally {
      setPlaying(false);
    }
  };

  const runDelete = async () => {
    if (!problemId) return;
    setConfirming(false);
    setDeleting(true);
    setDeleteError(undefined);
    try {
      await api.delete("/api/staff/problems/{problem_id}/", { params: { problem_id: problemId } });
      release();
      onDeleted();
    } catch (failed) {
      setDeleteError(failed instanceof ApiError ? failed : new ApiError(0, [{ path: "", code: "network" }]));
    } finally {
      setDeleting(false);
    }
  };

  const wargameOptions: Option[] = wargames.map((wargame) => ({ value: wargame.id, label: wargameName(wargame.id) }));
  if (!wargames.some((wargame) => wargame.id === draft.problem.wargame)) wargameOptions.push({ value: draft.problem.wargame, label: wargameName(draft.problem.wargame) });
  const ownPostures = (postures.data ?? []).filter((posture) => posture.wargame === draft.problem.wargame);
  const postureOptions: Option[] = ownPostures.filter((posture) => !leftByAcceptance(posture)).map((posture) => ({ value: posture.name, label: posture.name }));
  const startName = draft.round.posture ?? draft.start_posture?.name ?? "";
  const startOptions: Option[] = [{ value: "", label: t("staff.problem.posture_stock") }, ...postureOptions];
  if (startName && !postureOptions.some((option) => option.value === startName)) startOptions.push({ value: startName, label: startName });
  const pathed = errors.map((error) => ({ path: fieldName(error.path), text: errorLine(error) }));
  const startError = [textUnder(errors, "start_posture"), textUnder(errors, "round.posture")].filter(Boolean).join(" ") || undefined;
  const changeRound = (patch: Partial<Draft["round"]>) => change({ round: { ...draft.round, ...patch } });
  const chosenSteps = draft.round.bot_steps ?? [];
  const stepOptions: Option[] = (steps.data ?? []).map((step) => ({ value: step.id, label: tFor("bot_step", step.id) }));
  for (const step of chosenSteps) if (!stepOptions.some((option) => option.value === step)) stepOptions.push({ value: step, label: step });
  const toggleStep = (step: string, checked: boolean) => changeRound({
    bot_steps: stepOptions.map((option) => option.value).filter((value) => value === step ? checked : chosenSteps.includes(value)),
  });
  const bad = (path: string) => Boolean(textUnder(errors, path));

  const publish = (
    <PublishRow ruled
      end={problemId && (confirming
        ? <>
          <Button small tone="danger" busy={deleting} onClick={() => void runDelete()}>{t("staff.delete_confirm")}</Button>
          <Button small onClick={() => setConfirming(false)}>{t("common.cancel")}</Button>
        </>
        : <Button small busy={deleting} onClick={() => setConfirming(true)}>{t("staff.delete")}</Button>)}
      note={deleteError ? errorText(deleteError) : undefined}>
      <Switch checked={draft.problem.published} onChecked={(published) => changeProblem({ published })} label={t("staff.publish")} />
      <Text strong small>{draft.problem.published ? t("staff.published") : t("staff.unpublished")}</Text>
    </PublishRow>
  );

  return (
    <Stack gap="lg">
      <EditorCard>
        <EditorHead
          title={draft.problem.title || t("staff.problem.new_title")}
          actions={<>
            {problemId && <Button busy={playing} disabled={unsaved} onClick={() => void runPlay()}>{t("staff.problem.try_it")}</Button>}
            {problemId && <Button onClick={() => void runExport()}>{t("staff.export")}</Button>}
            <Button tone="primary" busy={create.busy || update.busy} disabled={problemId !== null && !unsaved} onClick={() => void runSave()}>{t("staff.save")}</Button>
          </>} />

        {stale && (
          <EditorStrip tone="danger" title={errorText(stale)}
            action={<Button small onClick={() => { update.reset(); setErrors([]); stored.reload(); }}>{t("common.reload")}</Button>}>
            <Text>{t("staff.stale_now", { revision: String(stale.param("current_revision") ?? "") })}</Text>
          </EditorStrip>
        )}
        {postureStale && (
          <EditorStrip tone="danger" title={t("staff.problem.posture_stale")}
            action={<Button small onClick={() => void reloadPosture()}>{t("common.reload")}</Button>} />
        )}
        {exportError && <EditorStrip tone="danger" title={errorText(exportError)} />}
        {playError && <EditorStrip tone="danger" title={errorText(playError)} />}
        {pathed.length > 0 && (
          <EditorStrip title={t("staff.save_errors_title")}>
            <ErrorList items={pathed} />
          </EditorStrip>
        )}
        {saved && !unsaved && <EditorStrip tone="ok" title={t("staff.saved")} />}

        <EditorSection ruled>
          <FormGrid>
            <Field label={t("col.wargame")} error={textUnder(errors, "problem.wargame")}>
              <Select value={draft.problem.wargame} options={wargameOptions} bad={bad("problem.wargame")} onValue={(wargame) => changeProblem({ wargame })} />
            </Field>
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
            <Field label={t("staff.problem.start_posture")} error={startError}>
              <Select value={startName} options={startOptions} bad={Boolean(startError)}
                onValue={(name) => {
                  const picked = ownPostures.find((posture) => posture.name === name);
                  const kept = draft.start_posture?.name === name ? draft.start_posture : null;
                  change({ start_posture: picked ? postureInline(picked) : kept, round: { ...draft.round, posture: picked || kept || !name ? null : name } });
                }} />
            </Field>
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
              <TextArea rows={24} value={draft.problem.body} bad={bad("problem.body")} onValue={(body) => changeProblem({ body })} />
            </Field>
          </FormGrid>
        </EditorSection>

        <EditorSection>
          {seatsAttack(draft.problem.side) && (
            <FormGrid>
              <MissionsEditor missions={draft.round.missions ?? []} errors={errors} onMissions={(missions) => changeRound({ missions })} />
            </FormGrid>
          )}
          {publish}
        </EditorSection>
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
