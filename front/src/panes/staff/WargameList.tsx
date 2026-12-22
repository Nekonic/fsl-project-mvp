import type { ComponentChildren } from "preact";
import { useEffect, useState } from "preact/hooks";
import { api, ApiError } from "../../api/client";
import { useResource } from "../../api/hooks";
import { to } from "../../links";
import { t, type ShownError } from "../../strings";
import { Button, ErrorNotice, Loading, PickList, Stack } from "../../ui";
import { readJsonFile } from "./document";
import { problemItem, problemsOf } from "./ProblemList";
import { checkStateWord, wargameNumber, type WargameBody, type WargameLine } from "./wargameDocument";
import { NEW, type WargamePlace } from "./wargamePlace";

export function wargameLineSub(line: Pick<WargameLine, "version" | "passed_version">): string[] {
  const version = line.version;
  const running = (version?.check_result as { state?: string } | null | undefined)?.state === "running";
  const latest = version
    ? [t("staff.wargame.version", { number: version.number }), checkStateWord(running ? "running" : version.check_state)].filter(Boolean).join(" ")
    : "";
  const passed = line.passed_version !== null && line.passed_version !== version?.number ? t("staff.wargame.passed_version", { number: line.passed_version }) : "";
  return [latest, passed].filter(Boolean);
}

export interface WargameListProps {
  at: WargamePlace;
  version: number;
  actions: ComponentChildren;
}

export function WargameList({ at, version, actions }: WargameListProps) {
  const listed = useResource("/api/staff/wargames/", {});
  const problems = useResource("/api/staff/problems/", {});
  const { reload } = listed;
  const { reload: reloadProblems } = problems;
  useEffect(() => {
    if (!version) return;
    reload();
    reloadProblems();
  }, [version, reload, reloadProblems]);
  if (listed.error) return <ErrorNotice error={listed.error} />;
  if (!listed.data || (!problems.data && !problems.error)) return <Loading>{t("common.loading")}</Loading>;
  const opened = at.tab === "problems" && typeof at.problem === "number" ? at.problem : null;
  const wargames = [...listed.data].sort((one, two) => wargameNumber(one.id) - wargameNumber(two.id) || one.id.localeCompare(two.id));
  return (
    <Stack>
      {problems.error && <ErrorNotice error={problems.error} />}
      <PickList beside title={at.wargame !== null && t("col.wargame")} actions={actions} groups={wargames.map((line) => ({
        head: {
          id: line.id,
          title: `${line.id} ${line.name}`,
          sub: wargameLineSub(line),
          href: to.staffWargame(line.id),
          current: line.id === at.wargame && opened === null,
        },
        title: t("col.problem"),
        action: <Button tone="link" small icon="plus" href={to.staffWargame(line.id, { tab: "problems", problem: NEW })}>{t("staff.problems.new")}</Button>,
        items: problemsOf(problems.data ?? [], line.id, opened).map((problem) => problemItem(problem, opened)),
      }))} />
    </Stack>
  );
}

export function wargameImportRefusal(read: { parsed: unknown } | null): string | null {
  if (!read) return "not_a_wargame_file";
  const { parsed } = read;
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed) || !("document" in parsed)) return "not_a_wargame_document";
  return null;
}

export function useWargameImport(onImported: (id: string) => void) {
  const [busy, setBusy] = useState(false);
  const [errors, setErrors] = useState<ShownError[]>([]);
  const pick = async (file: File) => {
    setBusy(true);
    setErrors([]);
    try {
      const read = await readJsonFile(file).then((parsed) => ({ parsed })).catch(() => null);
      const refusal = wargameImportRefusal(read);
      if (refusal || !read) {
        setErrors([{ path: "", code: refusal ?? "not_a_wargame_file" }]);
        return;
      }
      const said = await api.post("/api/staff/wargames/import/", { body: read.parsed as WargameBody });
      onImported(said.id);
    } catch (failed) {
      setErrors(failed instanceof ApiError ? failed.errors : [{ path: "", code: "network" }]);
    } finally {
      setBusy(false);
    }
  };
  return { busy, errors, pick };
}
