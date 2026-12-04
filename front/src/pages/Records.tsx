import type { Schemas } from "../api/client";
import { useResource, useSession } from "../api/hooks";
import { clock, day } from "../format";
import { to } from "../links";
import { ScoreReport, useReadAgainWhilePending } from "../panes/Score";
import type { PageProps } from "../routes";
import { AppPage } from "../shell/AppPage";
import { navigate, usePlace } from "../router";
import { t, tFor } from "../strings";
import { Badge, Button, ErrorNotice, Hero, Loading, PageBody, Row, Section, Stack, Table, type Column } from "../ui";
import { DebriefReport, readsAgain, stepsLine } from "./Debrief";
import { endReasonText, endedByText, problemOrNone } from "./roundText";
import { wargameName } from "../wargame";

type RecordLine = Schemas["RecordLine"];
type DebriefShown = Schemas["Debrief"];
type ScoreShown = Schemas["Score"];

function problemTitle(line: { problem_title: string | null; wargame: string | null }): string {
  return line.problem_title ?? (line.wargame ? wargameName(line.wargame) : "");
}

function wargameOrNone(line: { wargame: string | null }): string {
  return line.wargame ? wargameName(line.wargame) : "";
}

function endedAt(line: RecordLine): string {
  return line.ended ? `${day(line.ended)} ${clock(line.ended)}` : "";
}

export function playerOf(line: RecordLine, side: "attack" | "defence"): string {
  const named = (line as RecordLine & { attack_player?: string | null; defence_player?: string | null })[`${side}_player`];
  return typeof named === "string" ? named : "";
}

export function byEndDescending(lines: RecordLine[]): RecordLine[] {
  const at = (line: RecordLine) => (line.ended ? Date.parse(line.ended) : Number.NEGATIVE_INFINITY);
  return [...lines].sort((one, two) => at(two) - at(one));
}

export const RECORDS_PER_PAGE = 50;

export function pageOf(search: URLSearchParams): number {
  const asked = Number(search.get("page"));
  return Number.isInteger(asked) && asked > 1 ? asked : 1;
}

function RecordPages({ page, more }: { page: number; more: boolean }) {
  if (page === 1 && !more) return null;
  const go = (target: number) => navigate(target === 1 ? to.records() : `${to.records()}?page=${target}`);
  return (
    <Row>
      {page > 1 && <Button small onClick={() => go(page - 1)}>{t("records.page_previous")}</Button>}
      {more && <Button small onClick={() => go(page + 1)}>{t("records.page_next")}</Button>}
    </Row>
  );
}

export function Records(_props: PageProps) {
  const page = pageOf(usePlace().search);
  const records = useResource("/api/records/", { query: { limit: RECORDS_PER_PAGE + 1, offset: (page - 1) * RECORDS_PER_PAGE } });
  const lines = records.data ? byEndDescending(records.data.slice(0, RECORDS_PER_PAGE)) : undefined;
  const more = (records.data?.length ?? 0) > RECORDS_PER_PAGE;
  const staff = useSession().me?.is_staff === true;
  const title = t(staff ? "r26.nav.records.staff" : "page.records");
  const players: Column<RecordLine>[] = staff ? (["attack", "defence"] as const).map((side) => ({
    key: `${side}_player`, label: t(`col.${side}_player`), kind: "mono" as const, cell: (line: RecordLine) => playerOf(line, side),
  })) : [];
  const columns: Column<RecordLine>[] = [
    { key: "round", label: t("col.round"), kind: "strong", cell: (line) => t("round.name", { round: line.round_number }) },
    { key: "wargame", label: t("col.wargame"), kind: "nowrap", cell: wargameOrNone },
    { key: "problem", label: t("col.problem"), kind: "nowrap", cell: problemOrNone },
    { key: "matchup", label: t("col.matchup"), kind: "nowrap", cell: (line) => tFor("matchup", line.matchup) },
    ...players,
    { key: "steps", label: t("records.col.steps"), kind: "nowrap", cell: (line) => stepsLine(line.steps) },
    { key: "ended", label: t("records.col.ended"), kind: "mono", cell: endedAt },
    {
      key: "reason", label: t("col.result"), kind: "nowrap",
      cell: (line) => (line.incomplete ? <Badge tone="warn">{t("records.incomplete")}</Badge> : endReasonText(line)),
    },
    { key: "open", label: "", kind: "end", cell: (line) => <Button tone="link" small href={to.record(line.record)}>{t("records.open")}</Button> },
  ];
  return (
    <AppPage title={title} crumbs={[{ label: title }]}>
      <PageBody>
        <Section title={title}>
          <Stack>
            {records.error && <ErrorNotice error={records.error} />}
            {!records.data && records.loading && <Loading>{t("common.loading")}</Loading>}
            {lines && <Table columns={columns} rows={lines} rowKey={(line) => line.record} />}
            {lines && <RecordPages page={page} more={more} />}
          </Stack>
        </Section>
      </PageBody>
    </AppPage>
  );
}

function debriefOf(value: unknown): DebriefShown | null {
  return value && typeof value === "object" && "timeline" in value ? (value as DebriefShown) : null;
}

export function RecordPage({ params }: PageProps) {
  const id = Number(params.record);
  const shown = useResource("/api/records/{record_id}/", { params: { record_id: id } });
  const record = shown.data;
  const debrief = debriefOf(record?.debrief);
  useReadAgainWhilePending(readsAgain(debrief ? { ...debrief, pending: false } : null), shown.reload);
  const title = record ? t("round.name", { round: record.round_number }) : t("page.record");
  const listTitle = t(useSession().me?.is_staff ? "r26.nav.records.staff" : "page.records");
  const lead = record
    ? [problemTitle(record), endedAt(record)].filter(Boolean)
    : [];
  return (
    <AppPage title={t("page.record")} crumbs={[{ label: listTitle, href: to.records() }, { label: title }]}>
      <Hero icon="score" title={title} lead={lead}
        badge={record?.incomplete ? <Badge tone="warn">{t("records.incomplete")}</Badge> : undefined} />
      <PageBody>
        {shown.error && <ErrorNotice error={shown.error} />}
        {!record && !shown.error && <Loading>{t("common.loading")}</Loading>}
        {record && debrief && <DebriefReport debrief={{ ...debrief, pending: false }} endedBy={endedByText(record)} />}
        {record && !debrief && record.score ? <ScoreReport score={record.score as ScoreShown} /> : null}
      </PageBody>
    </AppPage>
  );
}
