import { useEffect, useState } from "preact/hooks";
import { api, ApiError } from "../../api/client";
import { useResource } from "../../api/hooks";
import { to } from "../../links";
import { t, type ShownError } from "../../strings";
import { ErrorNotice, Loading, PickList } from "../../ui";
import { readJsonFile } from "./document";
import { checkStateWord, type WargameBody, type WargameLine } from "./wargameDocument";

export interface WargameListProps {
  current: string | null;
  version: number;
}

export function wargameLineSub(line: Pick<WargameLine, "version" | "passed_version">): string[] {
  const version = line.version;
  const running = (version?.check_result as { state?: string } | null | undefined)?.state === "running";
  const latest = version
    ? [t("staff.wargame.version", { number: version.number }), checkStateWord(running ? "running" : version.check_state)].filter(Boolean).join(" ")
    : "";
  const passed = line.passed_version !== null && line.passed_version !== version?.number ? t("staff.wargame.passed_version", { number: line.passed_version }) : "";
  return [latest, passed].filter(Boolean);
}

export function WargameList({ current, version }: WargameListProps) {
  const listed = useResource("/api/staff/wargames/", {});
  const { reload } = listed;
  useEffect(() => {
    if (version) reload();
  }, [version, reload]);
  if (listed.loading && !listed.data) return <Loading>{t("common.loading")}</Loading>;
  if (listed.error) return <ErrorNotice error={listed.error} />;
  const items = (listed.data ?? []).map((line) => ({
    id: line.id,
    title: `${line.id} ${line.name}`,
    sub: wargameLineSub(line),
    href: to.staffWargame(line.id),
    current: line.id === current,
  }));
  return <PickList groups={[{ title: t("page.staff.wargames"), items }]} />;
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
