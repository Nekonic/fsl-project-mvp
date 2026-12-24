import { useEffect, useState } from "preact/hooks";
import { api, ApiError } from "../../api/client";
import { usePlace } from "../../router";
import { errorLine, type ShownError, t } from "../../strings";
import { ErrorList, Notice, FilePick } from "../../ui";
import { fieldName, readJsonFile, type DocumentBody } from "./document";
import { wargameFieldName, type WargameBody } from "./wargameDocument";

type Read = { parsed: unknown } | null;
type Kind = "problem" | "wargame";

export interface Imported {
  wargame: string;
  problem: number | null;
}

function importRefusal(read: Read): string | null {
  if (!read) return "not_a_problem_file";
  const { parsed } = read;
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return "not_a_problem_document";
  return null;
}

function wargameImportRefusal(read: Read): string | null {
  if (!read) return "not_a_wargame_file";
  const { parsed } = read;
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed) || !("document" in parsed)) return "not_a_wargame_document";
  return null;
}

function putInto(wargame: string, parsed: unknown): DocumentBody {
  const given = parsed as DocumentBody;
  return given.problem && typeof given.problem === "object" ? { ...given, problem: { ...given.problem, wargame } } : given;
}

async function send(file: File, into?: string): Promise<Imported> {
  const read: Read = await readJsonFile(file).then((parsed) => ({ parsed })).catch(() => null);
  const refusal = into === undefined ? wargameImportRefusal(read) : importRefusal(read);
  if (refusal) throw new ApiError(0, [{ path: "", code: refusal }]);
  if (into === undefined) {
    const said = await api.post("/api/staff/wargames/import/", { body: read?.parsed as WargameBody });
    return { wargame: said.id, problem: null };
  }
  const said = await api.post("/api/staff/problems/import/", { body: putInto(into, read?.parsed) });
  return { wargame: said.problem.wargame, problem: said.problem.id };
}

export function useImports(onImported: (made: Imported) => void) {
  const place = usePlace();
  const [busy, setBusy] = useState<Kind | null>(null);
  const [refused, setRefused] = useState<{ kind: Kind; errors: ShownError[] } | null>(null);
  useEffect(() => setRefused(null), [place.path, place.search.toString()]);
  const pick = async (file: File, into?: string) => {
    const kind: Kind = into === undefined ? "wargame" : "problem";
    setBusy(kind);
    setRefused(null);
    try {
      onImported(await send(file, into));
    } catch (failed) {
      setRefused({ kind, errors: failed instanceof ApiError ? failed.errors : [{ path: "", code: "network" }] });
    } finally {
      setBusy(null);
    }
  };
  const wargames = <FilePick label={t("staff.import")} small busy={busy === "wargame"} onFile={(file) => void pick(file)} />;
  const problemsOf = (wargame: string) => <FilePick label={t("staff.import")} small tone="link" busy={busy === "problem"} onFile={(file) => void pick(file, wargame)} />;
  return { wargames, problemsOf, errors: refused && <ImportErrors errors={refused.errors} nameOf={refused.kind === "wargame" ? wargameFieldName : fieldName} /> };
}

function ImportErrors({ errors, nameOf = fieldName }: { errors: ShownError[]; nameOf?: (path: string) => string }) {
  if (!errors.length) return null;
  return (
    <Notice tone="danger" title={t("staff.import_errors_title")}>
      <ErrorList items={errors.map((error) => ({ path: nameOf(error.path), text: errorLine(error) }))} />
    </Notice>
  );
}
