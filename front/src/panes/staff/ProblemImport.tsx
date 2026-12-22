import { useState } from "preact/hooks";
import { api, ApiError } from "../../api/client";
import { errorLine, type ShownError, t } from "../../strings";
import { ErrorList, Notice, FilePick } from "../../ui";
import { fieldName, readJsonFile, type DocumentBody } from "./document";

export function importRefusal(read: { parsed: unknown } | null): string | null {
  if (!read) return "not_a_problem_file";
  const { parsed } = read;
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return "not_a_problem_document";
  return null;
}

export function useProblemImport(onImported: (made: { id: number; wargame: string }) => void) {
  const [busy, setBusy] = useState(false);
  const [errors, setErrors] = useState<ShownError[]>([]);
  const pick = async (file: File) => {
    setBusy(true);
    setErrors([]);
    try {
      const read = await readJsonFile(file).then((parsed) => ({ parsed })).catch(() => null);
      const refusal = importRefusal(read);
      if (refusal || !read) {
        setErrors([{ path: "", code: refusal ?? "not_a_problem_file" }]);
        return;
      }
      const said = await api.post("/api/staff/problems/import/", { body: read.parsed as DocumentBody });
      onImported(said.problem);
    } catch (failed) {
      setErrors(failed instanceof ApiError ? failed.errors : [{ path: "", code: "network" }]);
    } finally {
      setBusy(false);
    }
  };
  return { busy, errors, pick };
}

export function ImportButton({ busy, onFile }: { busy: boolean; onFile: (file: File) => void }) {
  return <FilePick label={t("staff.import")} small busy={busy} onFile={onFile} />;
}

export function ImportErrors({ errors }: { errors: ShownError[] }) {
  if (!errors.length) return null;
  return (
    <Notice tone="danger" title={t("staff.import_errors_title")}>
      <ErrorList items={errors.map((error) => ({ path: fieldName(error.path), text: errorLine(error) }))} />
    </Notice>
  );
}
