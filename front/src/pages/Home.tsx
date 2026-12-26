import type { ComponentChildren } from "preact";
import { useCallback, useEffect, useMemo, useState } from "preact/hooks";
import { api, ApiError, openAllocation, type Schemas } from "../api/client";
import { useAction, useResource, useSession, type Resource } from "../api/hooks";
import { watchRounds } from "../api/watch";
import { to } from "../links";
import type { Matchup } from "../matchups";
import type { PageProps } from "../routes";
import { navigate, usePlace } from "../router";
import { ro } from "../format";
import { AppPage } from "../shell/AppPage";
import { t, tFor } from "../strings";
import {
  Badge, Button, Card, ErrorNotice, Group, Hero, InView, ListRow, Loading, Notice, PageBody, Section, Stack, Table, TargetHead, Text,
  Tile, Tiles, agentTileLook, phaseWordTone, problemTileLook, pvpTileLook, type Column, type TileLook,
} from "../ui";
import { useSecondsWhile } from "../elapsed";
import { NOT_FREE_YET, onceFree } from "../onceFree";
import { rememberRoundLine } from "../roundMemory";
import { readRoundAhead } from "../console/RoundHeader";
import { rangeAskOf } from "./rangeAsk";
import { closeWarningOf, endReasonText, problemOrNone, roundTitle } from "./roundText";
import { rememberWargames, rememberWargamesOf, wargameHost, wargameLead, wargameName } from "../wargame";

type Problem = Schemas["VisitorProblem"];
type Wargame = Schemas["VisitorWargame"];
type RoundLine = Schemas["RoundLine"];
type Side = Schemas["PlayerSideEnum"];
type HeldRange = Schemas["AllocationShown"] & { rounds?: RoundLine[] };

const sideLabel = (side: string) => tFor("side", side);

export interface Catalogue {
  wargames: Array<{ wargame: string; rounds: Problem[] }>;
}

function catalogueOf(wargames: Wargame[] | undefined, rounds: Problem[] = []): Catalogue {
  const order = (wargames ?? []).map((wargame) => wargame.id);
  for (const problem of rounds) if (!order.includes(problem.wargame)) order.push(problem.wargame);
  return {
    wargames: order.map((wargame) => ({ wargame, rounds: rounds.filter((problem) => problem.wargame === wargame) }))
      .filter((group) => group.rounds.length > 0),
  };
}

function mySides(line: RoundLine, username: string | undefined): Side[] {
  if (!username) return [];
  return line.players.filter((player) => player.client === "human" && player.username === username).map((player) => player.side);
}

function openSides(line: RoundLine): Side[] {
  return line.players.filter((player) => player.client === "human" && player.username === null).map((player) => player.side);
}

export function seatedNames(line: RoundLine): string {
  return line.players.filter((player) => player.client === "human" && player.username)
    .map((player) => `${sideLabel(player.side)} ${player.username}`).join(", ");
}

function heldRangeLine(range: HeldRange): string {
  if (range.ended_rounds > 0) return t("home.held_range.ended", { count: range.ended_rounds });
  return (range.rounds ?? []).some((line) => line.phase !== "ended") ? "" : t("home.held_range");
}

function heldRangeOf(error: ApiError | undefined): number | null {
  if (!error?.has("range_held")) return null;
  const held = Number(error.param("allocation"));
  return Number.isInteger(held) && held > 0 ? held : null;
}

function MyPlayers({ rounds, held }: { rounds: RoundLine[]; held: HeldRange[] }) {
  const username = useSession().me?.user;
  if (!rounds.length && !held.length) return null;
  return (
    <Card list>
      {held.map((range) => (
        <ListRow key={`a${range.allocation}`} id={t("allocation.name", { allocation: range.allocation })} href={to.allocation(range.allocation, rangeAskOf(range.allocation))}
          main={<><Text tone="heading">{wargameName(range.wargame)}</Text>{heldRangeLine(range) && <Text small>{heldRangeLine(range)}</Text>}</>}
          side={<Button tone="ghost" small href={to.allocation(range.allocation, rangeAskOf(range.allocation))}>{t("home.held_range.back")}</Button>} />
      ))}
      {rounds.map((line) => {
        const sides = mySides(line, username);
        return (
          <ListRow key={`r${line.round}`} id={t("round.name", { round: line.round })} href={sides[0] ? to.player(line.round, sides[0]) : to.result(line.round)}
            main={<><Text tone="heading">{roundTitle(line)}</Text><Text small>{tFor("matchup", line.matchup)}</Text></>}
            side={<>
              <Text tone={phaseWordTone(line.phase)}>{tFor("phase", line.phase)}</Text>
              {sides.map((side) => (
                <Button key={side} tone="ghost" small href={to.player(line.round, side)}>{t(side === "attack" ? "page.attack" : "page.defence")}</Button>
              ))}
            </>} />
        );
      })}
    </Card>
  );
}

function Joinable({ rounds }: { rounds: RoundLine[] }) {
  const join = useAction("post", "/api/rounds/{round_id}/players/{side}/join/");
  const take = async (round: number, side: Side) => {
    const joined = await join.run({ params: { round_id: String(round), side } });
    if (!joined) return;
    await readRoundAhead(round, true, joined.side);
    navigate(to.player(round, joined.side));
  };
  return (
    <Stack gap="sm">
      <ErrorNotice error={join.error} />
      <Card list>
        {rounds.map((line) => (
          <ListRow key={line.round} id={t("round.name", { round: line.round })}
            main={<><Text tone="heading">{roundTitle(line)}</Text><Text small>{tFor("matchup", line.matchup)}</Text>{seatedNames(line) && <Text small>{seatedNames(line)}</Text>}</>}
            side={openSides(line).map((side) => (
              <Button key={side} tone="primary" small busy={join.busy} onClick={() => void take(line.round, side)}>{t("home.join_side", { side: sideLabel(side), ro: ro(sideLabel(side)) })}</Button>
            ))} />
        ))}
      </Card>
    </Stack>
  );
}

interface RangeOpening {
  key: string;
  wargame: string;
  stop: AbortController;
  waiting?: boolean;
}

let rangeOpening: RangeOpening | null = null;
const rangeOpeningSeen = new Set<() => void>();

export function forgetRangeOpening(): void {
  rangeOpening?.stop.abort();
  rangeOpening = null;
  rangeOpeningSeen.clear();
}

function currentOpening(): RangeOpening | null {
  return rangeOpening;
}

function setRangeOpening(next: RangeOpening | null): void {
  rangeOpening = next;
  rangeOpeningSeen.forEach((seen) => seen());
}

function useRangeOpening(): RangeOpening | null {
  const [, seen] = useState(0);
  useEffect(() => {
    const changed = () => seen((was) => was + 1);
    rangeOpeningSeen.add(changed);
    return () => {
      rangeOpeningSeen.delete(changed);
      if (location.pathname !== to.home()) rangeOpening?.stop.abort();
    };
  }, []);
  return rangeOpening;
}

function answerLost(failed: unknown): boolean {
  return !(failed instanceof ApiError) || failed.status === 0 || (failed.status >= 500 && !failed.has("range_quota_full") && !failed.has(NOT_FREE_YET));
}

async function rangeMadeFor(wargame: string): Promise<number | null> {
  try {
    const held = await api.get("/api/allocations/", {});
    return held.find((range) => range.wargame === wargame && range.closed === null)?.allocation ?? null;
  } catch {
    return null;
  }
}

const OPENING_SHOWN_AFTER_S = 2;

interface OpenRefusal {
  wargame: string;
  problem: Problem;
  matchup: Matchup;
  error: ApiError;
}

function ReturnFirst({ range, onReturn }: { range: HeldRange | undefined; onReturn: () => void }) {
  const ending = closeWarningOf(range?.rounds ?? []);
  return (
    <Notice tone={ending ? "danger" : "warn"} action={<Button tone={ending ? "danger" : "primary"} small onClick={onReturn}>{t("home.range_held.return")}</Button>}>
      {t("home.range_held", { wargame: range ? wargameName(range.wargame) : "" })}{ending && ` ${ending}`}
    </Notice>
  );
}

const WAYS_TO_PLAY: Array<{ matchup: Matchup; label: string; look: TileLook }> = [
  { matchup: "pvp", label: tFor("matchup", "pvp"), look: pvpTileLook },
  { matchup: "def_vs_bot", label: t("lobby.player.bot"), look: agentTileLook },
  { matchup: "sandbox", label: tFor("matchup", "sandbox"), look: problemTileLook },
];

function openingKey(problem: Problem, matchup: Matchup): string {
  return `${problem.id}.${matchup}`;
}

interface ProblemGroupsProps {
  catalogue: Catalogue;
  onOpen: (problem: Problem, matchup: Matchup) => void;
  opening?: string | null;
  under?: (wargame: string) => ComponentChildren;
  settled?: boolean;
}

function ProblemGroups({ catalogue, onOpen, opening = null, under, settled = true }: ProblemGroupsProps) {
  const asked = Number(usePlace().search.get("problem"));
  return (
    <Stack gap="lg">
      {catalogue.wargames
        .map((group) => (
          <Group key={group.wargame}>
            <TargetHead eyebrow={t("home.target")} title={wargameName(group.wargame)} text={wargameLead(group.wargame) || undefined}
              tag={wargameHost(group.wargame) ? <Badge mono>{wargameHost(group.wargame)}</Badge> : undefined} />
            <Group>
              <Tiles>
                {group.rounds.flatMap((problem) => WAYS_TO_PLAY.map(({ matchup, label, look }, nth) => {
                  const key = openingKey(problem, matchup);
                  return (
                    <Tile key={key} icon={look.icon} tone={look.tone} label={label} title={problem.title} asked={settled && nth === 0 && problem.id === asked}
                      onOpen={opening === null ? () => onOpen(problem, matchup) : undefined}
                      action={<Button tone="primary" small busy={opening === key} disabled={opening !== null && opening !== key}
                        onClick={() => onOpen(problem, matchup)}>{t("home.open_range")}</Button>} />
                  );
                }))}
              </Tiles>
              {under?.(group.wargame)}
            </Group>
          </Group>
        ))}
    </Stack>
  );
}

function VisitorProblems({ catalogue }: { catalogue: Catalogue }) {
  return <ProblemGroups catalogue={catalogue} onOpen={(problem) => navigate(to.login(to.problem(problem.id)))} />;
}

function LearnerProblems({ catalogue, held, settled }: { catalogue: Catalogue; held: HeldRange[]; settled: boolean }) {
  const under = useRangeOpening();
  const opening = under?.key ?? null;
  const waitedFor = useSecondsWhile(under !== null);
  const [refused, setRefused] = useState<OpenRefusal | undefined>(undefined);
  const holding = heldRangeOf(refused?.error);
  const openRange = async (problem: Problem, matchup: Matchup, returned?: number) => {
    if (rangeOpening !== null) return;
    const stop = new AbortController();
    const { wargame } = problem;
    const mine: RangeOpening = { key: openingKey(problem, matchup), wargame, stop };
    const pressed = { problem: problem.id, matchup };
    setRangeOpening(mine);
    setRefused(undefined);
    try {
      if (returned) await api.post("/api/allocations/{allocation_id}/close/", { params: { allocation_id: returned }, signal: stop.signal });
      const allocation = await onceFree(() => openAllocation(wargame, { signal: stop.signal }), stop.signal, () => setRangeOpening({ ...mine, waiting: true }));
      navigate(to.allocation(allocation.allocation, pressed));
    } catch (failed) {
      if (stop.signal.aborted) return;
      const made = answerLost(failed) ? await rangeMadeFor(wargame) : null;
      if (made !== null) {
        navigate(to.allocation(made, pressed));
        return;
      }
      setRefused({ wargame, problem, matchup, error: failed instanceof ApiError ? failed : new ApiError(0, [{ path: "", code: "network" }]) });
    } finally {
      if (currentOpening()?.stop === stop) setRangeOpening(null);
    }
  };

  return (
    <ProblemGroups catalogue={catalogue} settled={settled} opening={opening} onOpen={(problem, matchup) => void openRange(problem, matchup)} under={(wargame) => (
      <>
        {under?.wargame === wargame && (under.waiting || waitedFor >= OPENING_SHOWN_AFTER_S) && (
          <InView when={under.key}><Loading>{t(under.waiting ? "home.range_wait" : "home.range_opening", { seconds: waitedFor })}</Loading></InView>
        )}
        {refused?.wargame === wargame && (
          <InView when={refused}>
            {holding !== null
              ? <ReturnFirst range={held.find((range) => range.allocation === holding)} onReturn={() => void openRange(refused.problem, refused.matchup, holding)} />
              : <ErrorNotice error={refused.error} />}
          </InView>
        )}
      </>
    )} />
  );
}

type RecordLine = Schemas["RecordLine"];

export const HOME_PAST_RECORDS = 10;

function latestFirst(records: RecordLine[]): RecordLine[] {
  return [...records].sort((one, other) => other.round_number - one.round_number);
}

function Past({ records }: { records: RecordLine[] }) {
  const columns: Column<RecordLine>[] = [
    { key: "name", label: t("col.round"), kind: "strong", cell: (line) => String(line.round_number) },
    { key: "wargame", label: t("col.wargame"), kind: "nowrap", cell: (line) => (line.wargame ? wargameName(line.wargame) : "") },
    { key: "problem", label: t("col.problem"), kind: "wrap", cell: problemOrNone },
    {
      key: "result", label: t("col.result"), kind: "nowrap",
      cell: (line) => (line.incomplete ? <Text tone="warn">{t("records.incomplete")}</Text> : endReasonText(line)),
    },
    { key: "open", label: "", kind: "end", cell: (line) => <Button tone="link" small href={to.record(line.record)}>{t("records.open")}</Button> },
  ];
  return (
    <Card pad="sm">
      <Stack gap="sm">
        <Table columns={columns} rows={records} rowKey={(line) => line.record} />
        {records.length > 0 && <Button tone="link" small href={to.records()}>{t("home.past_all")}</Button>}
      </Stack>
    </Card>
  );
}

interface ProblemListProps {
  error: ApiError | undefined;
  loading: boolean;
  children: ComponentChildren;
}

function ProblemList({ error, loading, children }: ProblemListProps) {
  return (
    <Section title={t("home.problems")} large>
      <ErrorNotice error={error} />
      {loading && <Loading>{t("common.loading")}</Loading>}
      {children}
    </Section>
  );
}

function firstReadOut({ data, error, loading }: Pick<Resource<unknown>, "data" | "error" | "loading">): boolean {
  return loading && !data && !error;
}

function LearnerHome({ problems }: { problems: (held: HeldRange[], settled: boolean) => ComponentChildren }) {
  const mineRounds = useResource("/api/rounds/", { query: { mine: true } });
  const heldRanges = useResource("/api/allocations/", {});
  const joinable = useResource("/api/rounds/", { query: { state: "joinable" } });
  const records = useResource("/api/records/", { query: { limit: HOME_PAST_RECORDS } });
  const reread = useCallback(() => {
    mineRounds.reload();
    heldRanges.reload();
    joinable.reload();
  }, [mineRounds.reload, heldRanges.reload, joinable.reload]);
  useEffect(() => watchRounds(reread), [reread]);

  rememberWargamesOf(heldRanges.data);
  rememberWargamesOf(records.data);
  for (const line of [...(mineRounds.data ?? []), ...(joinable.data ?? [])]) rememberRoundLine(line);
  const roundsMine = mineRounds.data ?? [];
  const roundsOpen = roundsMine.filter((line) => line.phase !== "ended").sort((one, other) => other.round - one.round);
  const mineIds = new Set(roundsMine.map((line) => line.round));
  const username = useSession().me?.user;
  const openSeats = roundsOpen.map((line) => `${line.round}:${mySides(line, username)[0] ?? ""}`).join(",");
  useEffect(() => {
    for (const seat of openSeats.split(",").filter(Boolean)) {
      const [id, side] = seat.split(":");
      void readRoundAhead(Number(id), false, side === "attack" || side === "defence" ? side : undefined);
    }
  }, [openSeats]);
  const joinableShown = (joinable.data ?? []).filter((line) => !mineIds.has(line.round) && openSides(line).length > 0).sort((one, other) => other.round - one.round);

  return (
    <>
      {(roundsOpen.length > 0 || (heldRanges.data ?? []).length > 0) && (
        <Section title={t("home.my_players")}>
          <MyPlayers rounds={roundsOpen} held={heldRanges.data ?? []} />
        </Section>
      )}
      {joinableShown.length > 0 && (
        <Section title={t("home.joinable")}>
          <Joinable rounds={joinableShown} />
        </Section>
      )}
      {problems(heldRanges.data ?? [], ![mineRounds, heldRanges, joinable].some(firstReadOut))}
      {(records.error || (records.data ?? []).length > 0) && (
        <Section title={t("home.past")}>
          <ErrorNotice error={records.error} />
          {records.data && <Past records={latestFirst(records.data)} />}
        </Section>
      )}
    </>
  );
}

export function Home(_props: PageProps) {
  const signedIn = useSession().me !== undefined;
  const problems = useResource("/api/problems/", {});
  const wargames = useResource("/api/wargames/", {});
  rememberWargames(wargames.data);
  const catalogue = useMemo(() => catalogueOf(wargames.data, problems.data), [wargames.data, problems.data]);
  const error = problems.error ?? wargames.error;
  const loading = [problems, wargames].some(firstReadOut);
  const listed = (tiles: ComponentChildren) => (loading || error || catalogue.wargames.length > 0) && (
    <ProblemList error={error} loading={loading}>{!loading && tiles}</ProblemList>
  );

  return (
    <AppPage title={t("page.home")}>
      <Hero title={t("brand")} lead={[t("brand.full")]} art />
      <PageBody>
        <Stack gap="lg">
          {signedIn
            ? <LearnerHome problems={(held, settled) => listed(<LearnerProblems catalogue={catalogue} held={held} settled={settled} />)} />
            : listed(<VisitorProblems catalogue={catalogue} />)}
        </Stack>
      </PageBody>
    </AppPage>
  );
}
