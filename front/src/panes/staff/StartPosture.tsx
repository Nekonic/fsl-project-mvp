import { useEffect, useState } from "preact/hooks";
import type { ApiError } from "../../api/client";
import { errorText, t, type ShownError } from "../../strings";
import { Button, Code, CodeEditor, EditorGroup, EditorSection, FieldNote, FilePane, Loading, Text } from "../../ui";
import { textAt, type DraftPosture } from "./document";
import type { WargameLine } from "./wargameDocument";

const RULES = "start_posture.suricata_rules";
const WAF = "start_posture.waf_files";

export interface StartPostureProps {
  posture: DraftPosture | null;
  wargame: WargameLine | undefined;
  unread: ApiError | undefined;
  errors: ShownError[];
  ruled: boolean;
  onEdit: () => void;
  onPosture: (posture: DraftPosture) => void;
  onOwn: () => void;
}

export function StartPosture({ posture, wargame, unread, errors, ruled, onEdit, onPosture, onOwn }: StartPostureProps) {
  const [picked, setPicked] = useState("");
  const editable = wargame?.waf_files ?? [];
  const given = Object.keys(posture?.waf_files ?? {});
  const files = [...editable, ...given.filter((path) => !editable.includes(path))]
    .map((path) => ({ path, error: textAt(errors, `${WAF}.${path}`) }));
  useEffect(() => {
    const refused = files.find((file) => file.error);
    if (refused) setPicked(refused.path);
  }, [errors]);

  if (!wargame && !unread) return <EditorSection title={t("staff.problem.start_posture")} ruled={ruled}><Loading>{t("common.loading")}</Loading></EditorSection>;
  const own = wargame?.ids_rules ?? "";
  if (!posture) {
    return (
      <EditorSection title={t("staff.problem.start_posture")} ruled={ruled}
        action={<Button small disabled={!wargame} onClick={onEdit}>{t("staff.problem.start_posture_edit")}</Button>}>
        <FieldNote>{unread && errorText(unread)}</FieldNote>
        <EditorGroup label={t("pane.ids_rules")}>
          {own.trim() ? <Code>{own.trimEnd()}</Code> : <Text>{t("common.none")}</Text>}
        </EditorGroup>
        <EditorGroup label={t("pane.waf")}><Text>{t("staff.problem.start_waf")}</Text></EditorGroup>
      </EditorSection>
    );
  }
  const file = files.find((one) => one.path === picked) ?? files.find((one) => posture.waf_files[one.path]?.trim()) ?? files[0];
  const rulesError = textAt(errors, RULES);
  return (
    <EditorSection title={t("staff.problem.start_posture")} ruled={ruled}
      action={<Button small onClick={onOwn}>{t("staff.problem.start_posture_own")}</Button>}>
      <FieldNote>{unread && errorText(unread)}</FieldNote>
      <EditorGroup label={t("pane.ids_rules")}>
        <CodeEditor minLines={12} value={posture.suricata_rules ?? own} label={t("pane.ids_rules")} bad={Boolean(rulesError)}
          onValue={(text) => onPosture({ ...posture, suricata_rules: text === own ? null : text })} />
        <FieldNote>{rulesError}</FieldNote>
      </EditorGroup>
      <EditorGroup label={t("pane.waf")}>
        <FieldNote>{textAt(errors, WAF)}</FieldNote>
        {file && (
          <FilePane files={files.map((one) => ({ path: one.path, bad: Boolean(one.error) }))} current={file.path} onPick={setPicked} label={t("pane.waf")}>
            <Text small mono>{file.path}</Text>
            <CodeEditor minLines={12} value={posture.waf_files[file.path] ?? ""} label={file.path} bad={Boolean(file.error)}
              onValue={(text) => {
                setPicked(file.path);
                onPosture({ ...posture, waf_files: { ...posture.waf_files, [file.path]: text } });
              }} />
            <FieldNote>{file.error}</FieldNote>
          </FilePane>
        )}
      </EditorGroup>
    </EditorSection>
  );
}
