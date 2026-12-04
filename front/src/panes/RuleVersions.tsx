import { useEffect, useRef } from "preact/hooks";
import type { Schemas } from "../api/client";
import { useResource } from "../api/hooks";
import { clock } from "../format";
import { t, tFor, type StringKey } from "../strings";
import { AsideCard, ErrorNotice, Loading, Pane, RowLine, Table, Text, type Column, type TextTone } from "../ui";
import type { PaneProps } from "./types";
import { useDockTitle } from "../console/dockTitle";
import { APPLIED_LINES_FIT } from "../layouts";

export type Engine = "ids" | "waf";
export type AppliedVersion = Schemas["AppliedVersion"];

export interface EngineVersion extends AppliedVersion {
  engine: Engine;
}

const VERSIONS_PATH = {
  ids: "/api/rounds/{round_id}/defence/ids/rules/versions/",
  waf: "/api/rounds/{round_id}/defence/waf/versions/",
} as const;

const APPLY_EVENTS = ["rule.applied", "round.started", "round.ended"];
export const UNRECORDED_REREAD_MS = 5_000;

const versionReaders = new Map<string, Set<() => void>>();

const answeredVersions = new Map<string, AppliedVersion[]>();

export function reloadRuleVersions(round: number, engine: Engine): void {
  versionReaders.get(`${round}:${engine}`)?.forEach((reload) => reload());
}

export function showAnsweredVersion(round: number, engine: Engine, version: AppliedVersion): void {
  const key = `${round}:${engine}`;
  answeredVersions.set(key, [...(answeredVersions.get(key) ?? []).filter((one) => one.version !== version.version), version]);
  reloadRuleVersions(round, engine);
}

export function withAnsweredVersions(key: string, read: AppliedVersion[] | undefined): AppliedVersion[] {
  const answered = answeredVersions.get(key) ?? [];
  const known = new Set((read ?? []).map((one) => one.version));
  const waiting = answered.filter((one) => !known.has(one.version));
  if (read !== undefined && waiting.length !== answered.length) {
    if (waiting.length) answeredVersions.set(key, waiting);
    else answeredVersions.delete(key);
  }
  return [...(read ?? []), ...waiting];
}

export function useRereadUntilRecorded(round: number, engine: Engine, recorded: boolean | undefined, ended: boolean, reread: () => void, paused = false): void {
  const was = useRef(recorded);
  useEffect(() => {
    if (was.current === false && recorded === true) reloadRuleVersions(round, engine);
    was.current = recorded;
    if (recorded !== false || ended || paused) return undefined;
    const timer = setInterval(reread, UNRECORDED_REREAD_MS);
    return () => clearInterval(timer);
  }, [round, engine, recorded, ended, reread, paused]);
}

export function useRuleVersions(round: number, engine: Engine) {
  const shown = useResource(VERSIONS_PATH[engine], { params: { round_id: round } }, { refreshOn: { round, kinds: APPLY_EVENTS } });
  const { reload } = shown;
  useEffect(() => {
    const key = `${round}:${engine}`;
    const readers = versionReaders.get(key) ?? new Set<() => void>();
    versionReaders.set(key, readers);
    readers.add(reload);
    return () => {
      readers.delete(reload);
      if (!readers.size) versionReaders.delete(key);
    };
  }, [round, engine, reload]);
  const versions: EngineVersion[] = withAnsweredVersions(`${round}:${engine}`, shown.data).map((one) => ({ ...one, engine }));
  const head = versions.reduce<EngineVersion | undefined>((best, one) => (!best || one.version > best.version ? one : best), undefined);
  return { versions, head, error: shown.error, loading: shown.loading && !shown.data && !versions.length, reload: shown.reload };
}

export function versionNoteKey(version: AppliedVersion): StringKey | null {
  if (version.tested === null) return version.source === "setup" ? "versions.starting_rules" : null;
  return version.same_as_tested ? null : "versions.not_same_as_tested";
}

const NOTE_TONE: Partial<Record<StringKey, TextTone>> = {
  "versions.not_same_as_tested": "warn",
};

export function VersionNote({ version }: { version: AppliedVersion }) {
  const key = versionNoteKey(version);
  if (key === null) return null;
  return <Text tone={NOTE_TONE[key]}>{t(key)}</Text>;
}

const ENGINE_ORDER: Engine[] = ["waf", "ids"];

function appliedSecond(row: EngineVersion): number {
  return row.applied_at ? Math.floor(Date.parse(row.applied_at) / 1000) : 0;
}

export function appliedOrder(rows: EngineVersion[]): EngineVersion[] {
  const starting = (row: EngineVersion) => (row.source === "setup" ? 1 : 0);
  return [...rows].sort((a, b) => starting(a) - starting(b)
    || appliedSecond(b) - appliedSecond(a)
    || ENGINE_ORDER.indexOf(a.engine) - ENGINE_ORDER.indexOf(b.engine)
    || b.version - a.version);
}

function engineLabel(engine: Engine): string {
  return tFor("engine", engine);
}

const COLUMNS: Column<EngineVersion>[] = [
  { key: "engine", label: t("col.engine"), cell: (row) => engineLabel(row.engine) },
  { key: "version", label: t("versions.col.version"), kind: "num", cell: (row) => row.version },
  { key: "at", label: t("versions.col.applied_at"), kind: "mono", cell: (row) => clock(row.applied_at) },
  { key: "source", label: t("versions.col.source"), cell: (row) => tFor("versions.source", row.source) },
  { key: "sha", label: t("versions.col.sha"), kind: "mono", cell: (row) => row.sha.slice(0, 12) },
  { key: "note", label: t("versions.col.tested"), cell: (row) => <VersionNote version={row} /> },
];

export function RuleVersions({ round, placement }: PaneProps) {
  const ids = useRuleVersions(round, "ids");
  const waf = useRuleVersions(round, "waf");
  const all = appliedOrder([...ids.versions, ...waf.versions]);
  const error = ids.error ?? waf.error;
  const loading = ids.loading || waf.loading;
  const body = loading ? <Loading>{t("common.loading")}</Loading> : error ? <ErrorNotice error={error} /> : null;
  useDockTitle(t("pane.applied"), all.length > APPLIED_LINES_FIT ? t("common.count", { count: all.length }) : undefined);

  if (placement === "main") {
    return (
      <Pane title={t("versions.title")}>
        {body ?? <Table columns={COLUMNS} rows={all} rowKey={(row) => `${row.engine}-${row.version}`} variant="grid" />}
      </Pane>
    );
  }
  if (error) return <AsideCard><ErrorNotice error={error} /></AsideCard>;
  return (
    <AsideCard>
      {all.map((row) => (
        <RowLine key={`${row.engine}-${row.version}`}>
          <span>{t("versions.line", { engine: engineLabel(row.engine), version: row.version })}</span>
          <span class="row-line-time">{clock(row.applied_at)}</span>
          <VersionNote version={row} />
        </RowLine>
      ))}
      {ENGINE_ORDER.slice(all.length).map((engine) => (
        <div key={`reserved-${engine}`} class="row-line is-reserved" aria-hidden="true">
          <span>{"\u00a0"}</span>
        </div>
      ))}
    </AsideCard>
  );
}
