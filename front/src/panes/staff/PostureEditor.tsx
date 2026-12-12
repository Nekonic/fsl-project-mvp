import { useEffect, useState } from "preact/hooks";
import { useAction, useResource } from "../../api/hooks";
import { useLeaveGuard } from "../../router";
import { errorText, type ShownError, t } from "../../strings";
import {
  Button, ErrorNotice, Field, FormGrid, Input, Loading, Select, Text, type Option, type FileChoice,
  EditorBand, EditorCard, EditorFoot, EditorSection, FilePane, CodeEditor,
} from "../../ui";
import { rememberWargames, wargameName } from "../../wargame";
import { filledFiles, textUnder, type Posture, type PostureBody } from "./document";

export interface PostureEditorProps {
  postureId: number | null;
  copyOf?: number | null;
  copyHref?: (id: number) => string;
  onSaved: (id: number) => void;
  onName?: (id: number, name: string) => void;
}

interface PostureDraft {
  wargame: string;
  name: string;
  suricata_rules: string;
  waf_files: Record<string, string>;
}

function blankPosture(wargame: string): PostureDraft {
  return { wargame, name: "", suricata_rules: "", waf_files: {} };
}

function draftOf(posture: Posture, name: string): PostureDraft {
  return { wargame: posture.wargame, name, suricata_rules: posture.suricata_rules ?? "", waf_files: { ...posture.waf_files } };
}

function bodyOf(draft: PostureDraft): PostureBody {
  return { wargame: draft.wargame, name: draft.name, suricata_rules: draft.suricata_rules, waf_files: filledFiles(draft.waf_files) };
}

export function PostureEditor({ postureId, copyOf = null, copyHref, onSaved, onName }: PostureEditorProps) {
  const readId = postureId ?? copyOf;
  const stored = useResource("/api/staff/postures/{posture_id}/", readId ? { params: { posture_id: readId } } : null);
  const wargames = useResource("/api/staff/wargames/", {}).data ?? [];
  rememberWargames(wargames);
  const [draft, setDraft] = useState<PostureDraft | null>(null);
  const [baseline, setBaseline] = useState("");
  const [errors, setErrors] = useState<ShownError[]>([]);
  const [saved, setSaved] = useState(false);
  const [chosenFile, setFile] = useState("");
  const create = useAction("post", "/api/staff/postures/");
  const update = useAction("put", "/api/staff/postures/{posture_id}/");
  const saveError = postureId ? update.error : create.error;
  const stale = Boolean(update.error?.has("stale_revision"));

  const load = (loaded: PostureDraft) => {
    setDraft(loaded);
    setBaseline(JSON.stringify(postureId ? loaded : blankPosture(loaded.wargame)));
  };
  useEffect(() => {
    if (!stored.data) return;
    load(draftOf(stored.data, postureId ? stored.data.name : ""));
    if (postureId) onName?.(postureId, stored.data.name);
  }, [stored.data]);
  useEffect(() => {
    if (readId === null && draft === null && wargames.length) load(blankPosture(wargames[0]?.id ?? ""));
  }, [readId, draft, wargames]);
  useEffect(() => {
    setErrors((saveError?.errors ?? []).filter((error) => error.code !== "stale_revision"));
  }, [saveError]);
  const unsaved = draft !== null && JSON.stringify(draft) !== baseline;
  const release = useLeaveGuard(unsaved ? t("staff.unsaved") : null);

  if (readId !== null && stored.error) return <ErrorNotice error={stored.error} />;
  if (!draft) return <Loading>{t("common.loading")}</Loading>;

  const change = (patch: Partial<PostureDraft>) => {
    setDraft({ ...draft, ...patch });
    setSaved(false);
  };
  const editable = wargames.find((wargame) => wargame.id === draft.wargame)?.waf_files ?? [];
  const listed = [...editable, ...Object.keys(draft.waf_files).filter((path) => !editable.includes(path))];
  const file = listed.includes(chosenFile) ? chosenFile : listed[0] ?? "";
  const fileError = textUnder(errors, `waf_files.${file}`);
  const files: FileChoice[] = listed.map((path) => ({ path, bad: Boolean(textUnder(errors, `waf_files.${path}`)) }));
  const rulesError = textUnder(errors, "suricata_rules");
  const wafError = textUnder(errors, "waf_files");

  const runSave = async () => {
    const body = bodyOf(draft);
    const said = postureId && stored.data
      ? await update.run({ params: { posture_id: postureId }, body: { ...body, base_revision: stored.data.revision } })
      : await create.run({ body });
    if (!said) return;
    setErrors([]);
    setSaved(true);
    const kept = draftOf(said, said.name);
    setDraft(kept);
    setBaseline(JSON.stringify(kept));
    if (postureId) stored.setData(said);
    onName?.(said.id, said.name);
    release();
    onSaved(said.id);
  };

  const wargameOptions: Option[] = wargames.map((wargame) => ({ value: wargame.id, label: wargameName(wargame.id) }));
  const generalErrors = errors.filter((error) => !error.path);
  const status = stale
    ? { tone: "danger" as const, text: t("staff.posture.stale") }
    : errors.length
    ? { tone: "danger" as const, text: generalErrors.length ? errorText({ errors: generalErrors }) : t("staff.posture.error_count", { count: errors.length }) }
    : saved ? { tone: "ok" as const, text: t("staff.saved") } : { tone: "plain" as const, text: unsaved ? t("staff.posture.unsaved") : "" };

  return (
    <EditorCard>
      <EditorSection ruled>
        <FormGrid>
          <Field label={t("staff.posture.name")} error={textUnder(errors, "name")}>
            <Input value={draft.name} bad={Boolean(textUnder(errors, "name"))} onValue={(name) => change({ name })} />
          </Field>
          <Field label={t("col.wargame")} error={textUnder(errors, "wargame")}>
            <Select value={draft.wargame} options={wargameOptions} disabled={postureId !== null} onValue={(wargame) => change({ wargame })} />
          </Field>
        </FormGrid>
      </EditorSection>

      <EditorBand title={t("pane.ids_rules")} />
      <EditorSection ruled>
        <CodeEditor minLines={12} value={draft.suricata_rules} label={t("pane.ids_rules")} bad={Boolean(rulesError)}
          onValue={(suricata_rules) => change({ suricata_rules })} />
        {rulesError && <Text tone="danger" small>{rulesError}</Text>}
      </EditorSection>

      <EditorBand title={t("pane.waf")} />
      <EditorSection>
        {wafError && !fileError && <Text tone="danger" small>{wafError}</Text>}
        <FilePane files={files} current={file} onPick={setFile} label={t("staff.posture.waf_files")}>
          <Text small mono>{file}</Text>
          <CodeEditor minLines={12} value={draft.waf_files[file] ?? ""} label={file} bad={Boolean(fileError)}
            onValue={(text) => change({ waf_files: { ...draft.waf_files, [file]: text } })} />
          {fileError && <Text tone="danger" small>{fileError}</Text>}
        </FilePane>
      </EditorSection>

      <EditorFoot tone={status.tone} status={status.text}>
        {stale && <Button onClick={() => { update.reset(); setErrors([]); stored.reload(); }}>{t("common.reload")}</Button>}
        {postureId !== null && copyHref && <Button href={copyHref(postureId)}>{t("staff.posture.copy")}</Button>}
        <Button tone="primary" busy={create.busy || update.busy} onClick={() => void runSave()}>{t("staff.save")}</Button>
      </EditorFoot>
    </EditorCard>
  );
}
