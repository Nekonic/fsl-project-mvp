import { useEffect, useState } from "preact/hooks";
import type { Schemas } from "../api/client";
import { useResource, useSession } from "../api/hooks";
import { clock, day } from "../format";
import { to } from "../links";
import { ScoreReport } from "../panes/Score";
import type { PageProps } from "../routes";
import { AppPage } from "../shell/AppPage";
import { navigate, usePlace } from "../router";
import { t, tFor } from "../strings";
import { Button, ErrorNotice, Form, Hero, Input, Loading, Notice, PageBody, Parts, Row, Stack, Table, Text, type Column } from "../ui";
import { botFailed, endReasonText, problemOrNone } from "./roundText";
import { rememberWargamesOf, wargameName } from "../wargame";

type RecordLine = Schemas["RecordLine"];

const SIDES = ["attack", "defence"] as const;
const AGENT_SIDE: Partial<Record<string, "attack" | "defence">> = { def_vs_bot: "attack", atk_vs_bot: "defence" };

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
  return line[`${side}_player`] ?? "";
}

function seatedOn(line: RecordLine, side: "attack" | "defence"): string {
  if (side !== AGENT_SIDE[line.matchup]) return playerOf(line, side);
  const step = line.steps[side];
  return step ? t("lobby.player.step", { step: tFor("bot_step", step) }) : t("lobby.player.bot");
}

function sidesOf(line: RecordLine, username: string | undefined): Array<"attack" | "defence"> {
  return username ? SIDES.filter((side) => side !== AGENT_SIDE[line.matchup] && playerOf(line, side) === username) : [];
}

function roleOf(line: RecordLine, username: string | undefined): string {
  const sides = sidesOf(line, username);
  return sides.length > 1 ? t("side.both") : sides[0] ? tFor("side", sides[0]) : "";
}

function opponentOf(line: RecordLine, username: string | undefined): string {
  const sides = sidesOf(line, username);
  return SIDES.filter((side) => !sides.includes(side)).map((side) => seatedOn(line, side)).filter(Boolean).join(", ");
}

function whoPlayed(line: RecordLine): string[] {
  return SIDES.map((side) => {
    const step = line.steps[side];
    if (side === AGENT_SIDE[line.matchup]) return [tFor("matchup", line.matchup), step && tFor("bot_step", step)].filter(Boolean).join(" ");
    const player = playerOf(line, side);
    return player && `${t(`col.${side}_player`)} ${player}`;
  }).filter(Boolean);
}

function byEndDescending(lines: RecordLine[]): RecordLine[] {
  const at = (line: RecordLine) => (line.ended ? Date.parse(line.ended) : Number.NEGATIVE_INFINITY);
  return [...lines].sort((one, two) => at(two) - at(one));
}

export const RECORDS_PER_PAGE = 50;

function pageOf(search: URLSearchParams): number {
  const asked = Number(search.get("page"));
  return Number.isInteger(asked) && asked > 1 ? asked : 1;
}

function recordsAt(page: number, player: string): string {
  const query = new URLSearchParams({ ...(player && { player }), ...(page > 1 && { page: String(page) }) }).toString();
  return query ? `${to.records()}?${query}` : to.records();
}

function PlayerSearch({ player }: { player: string }) {
  const [typed, setTyped] = useState(player);
  useEffect(() => setTyped(player), [player]);
  return (
    <Form onSubmit={() => navigate(recordsAt(1, typed.trim()))}>
      <Row>
        <Text strong>{t("records.player")}</Text>
        <span class="input-name"><Input type="search" value={typed} onValue={setTyped} aria-label={t("records.player")} /></span>
        <Button type="submit">{t("records.search")}</Button>
      </Row>
    </Form>
  );
}

function RecordPages({ page, player, more }: { page: number; player: string; more: boolean }) {
  if (page === 1 && !more) return null;
  const go = (target: number) => navigate(recordsAt(target, player));
  return (
    <Row>
      {page > 1 && <Button small onClick={() => go(page - 1)}>{t("records.page_previous")}</Button>}
      {more && <Button small onClick={() => go(page + 1)}>{t("records.page_next")}</Button>}
    </Row>
  );
}

export function Records(_props: PageProps) {
  const { search } = usePlace();
  const page = pageOf(search);
  const player = search.get("player")?.trim() ?? "";
  const records = useResource("/api/records/", {
    query: { limit: RECORDS_PER_PAGE + 1, offset: (page - 1) * RECORDS_PER_PAGE, player: player || undefined },
  });
  rememberWargamesOf(records.data);
  const lines = records.data ? byEndDescending(records.data.slice(0, RECORDS_PER_PAGE)) : undefined;
  const more = (records.data?.length ?? 0) > RECORDS_PER_PAGE;
  const me = useSession().me;
  const staff = me?.is_staff === true;
  const title = t(staff ? "nav.records.staff" : "page.records");
  const players: Column<RecordLine>[] = staff
    ? SIDES.map((side) => ({ key: side, label: t(`col.${side}_player`), kind: "nowrap" as const, cell: (line: RecordLine) => seatedOn(line, side) }))
    : [
      { key: "role", label: t("col.role"), kind: "nowrap", cell: (line) => roleOf(line, me?.user) },
      { key: "opponent", label: t("round.opponent"), kind: "nowrap", cell: (line) => opponentOf(line, me?.user) },
    ];
  const columns: Column<RecordLine>[] = [
    { key: "round", label: t("col.round"), kind: "strong", cell: (line) => String(line.round_number) },
    { key: "wargame", label: t("col.wargame"), kind: "nowrap", cell: wargameOrNone },
    ...(lines?.some(problemOrNone) ? [{ key: "problem", label: t("col.problem"), cell: problemOrNone }] : []),
    ...players,
    { key: "ended", label: t("records.col.ended"), kind: "mono", cell: endedAt },
    {
      key: "reason", label: t("col.result"),
      cell: (line) => (line.incomplete ? <Text tone="warn">{t("records.incomplete")}</Text> : endReasonText(line)),
    },
    { key: "open", label: "", kind: "end", cell: (line) => <Button tone="link" small href={to.record(line.record)}>{t("records.open")}</Button> },
  ];
  return (
    <AppPage title={title} crumbs={[{ label: title }]}>
      <PageBody>
        <Stack>
          {staff && <PlayerSearch player={player} />}
          {records.error && <ErrorNotice error={records.error} />}
          {!records.data && records.loading && <Loading>{t("common.loading")}</Loading>}
          {lines && <Table columns={columns} rows={lines} rowKey={(line) => line.record} />}
          {lines && <RecordPages page={page} player={player} more={more} />}
        </Stack>
      </PageBody>
    </AppPage>
  );
}

export function RecordPage({ params }: PageProps) {
  const id = Number(params.record);
  const shown = useResource("/api/records/{record_id}/", { params: { record_id: id } });
  const record = shown.data;
  rememberWargamesOf(record && [record]);
  const title = record ? t("round.name", { round: record.round_number }) : t("page.record");
  const listTitle = t(useSession().me?.is_staff ? "nav.records.staff" : "page.records");
  const heading = record ? problemTitle(record) || title : t("page.record");
  const lead = (record ? [
    [endReasonText(record), record.incomplete && t("records.incomplete"), endedAt(record)].filter(Boolean),
    whoPlayed(record),
  ] : []).filter((parts) => parts.length).map((parts) => <Parts items={parts} />);
  return (
    <AppPage title={t("page.record")} crumbs={[{ label: listTitle, href: to.records() }, { label: title }]}>
      <Hero title={heading} lead={lead} />
      <PageBody>
        {shown.error && <ErrorNotice error={shown.error} />}
        {!record && !shown.error && <Loading>{t("common.loading")}</Loading>}
        {record && botFailed(record) && <Notice tone="warn">{t("result.bot_failed")}</Notice>}
        {record?.score && !botFailed(record) ? <ScoreReport score={{ pending: false, ...record.score }} incomplete={record.incomplete} /> : null}
      </PageBody>
    </AppPage>
  );
}
