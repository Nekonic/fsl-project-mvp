import { useCallback, useEffect, useMemo, useState } from "preact/hooks";
import { api, ApiError, openAllocation, type Schemas } from "../api/client";
import { useAction, useResource, useSession } from "../api/hooks";
import { watchRounds } from "../api/watch";
import { to } from "../links";
import type { PageProps } from "../routes";
import { navigate } from "../router";
import { ro } from "../format";
import { AppPage } from "../shell/AppPage";
import { t, tFor } from "../strings";
import {
  Badge, Button, Card, ErrorNotice, Group, Hero, InView, ListRow, Loading, Notice, PageBody, Section, Stack, Table, TargetHead, Text,
  Tile, Tiles, phaseWordTone, pvpTileLook, sideTileLook, type Column,
} from "../ui";
import { useSecondsWhile } from "../elapsed";
import { rememberRoundLine } from "../roundMemory";
import { readRoundAhead } from "../console/RoundHeader";
import { rangeAskOf } from "./rangeAsk";
import { matchupFor } from "./RoundLobby";
import { closeWarningOf, endReasonText, problemOrNone, roundTitle } from "./roundText";
import { rememberWargames, rememberWargamesOf, wargameHost, wargameLead, wargameName } from "../wargame";

type Problem = Schemas["LearnerProblemSummary"];
type Wargame = Schemas["LearnerWargame"];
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
    wargames: order.map((wargame) => ({ wargame, rounds: rounds.filter((problem) => problem.wargame === wargame) })),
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
    navigate(to.player(round, joined.side), true);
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

const NOT_FREE_YET = "range_not_free_yet";
const NOT_FREE_TRIES = 60;
const NOT_FREE_AGAIN_S = 5;

function pause(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    const timer = setTimeout(resolve, ms);
    signal.addEventListener("abort", () => { clearTimeout(timer); resolve(); }, { once: true });
  });
}

async function openOnceFree(wargame: string, signal: AbortSignal, onWait: () => void) {
  for (let left = NOT_FREE_TRIES; ; left -= 1) {
    try {
      return await openAllocation(wargame, { signal });
    } catch (failed) {
      if (!(failed instanceof ApiError) || !failed.has(NOT_FREE_YET) || left === 0) throw failed;
      onWait();
      await pause((Number(failed.param("retry_after")) || NOT_FREE_AGAIN_S) * 1000, signal);
    }
  }
}

interface OpenRefusal {
  wargame: string;
  problem?: Problem;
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

function ProblemTiles({ catalogue, held }: { catalogue: Catalogue; held: HeldRange[] }) {
  const under = useRangeOpening();
  const opening = under?.key ?? null;
  const waitedFor = useSecondsWhile(under?.waiting === true);
  const [refused, setRefused] = useState<OpenRefusal | undefined>(undefined);
  const holding = heldRangeOf(refused?.error);
  const openRange = async (wargame: string, problem?: Problem, returned?: number) => {
    if (rangeOpening !== null) return;
    const stop = new AbortController();
    const mine: RangeOpening = { key: problem ? String(problem.id) : wargame, wargame, stop };
    const pressed = problem ? { problem: problem.id, matchup: matchupFor(problem) ?? undefined } : { matchup: "pvp" };
    setRangeOpening(mine);
    setRefused(undefined);
    try {
      if (returned) await api.post("/api/allocations/{allocation_id}/close/", { params: { allocation_id: returned }, signal: stop.signal });
      const allocation = await openOnceFree(wargame, stop.signal, () => setRangeOpening({ ...mine, waiting: true }));
      navigate(to.allocation(allocation.allocation, pressed));
    } catch (failed) {
      if (stop.signal.aborted) return;
      const made = answerLost(failed) ? await rangeMadeFor(wargame) : null;
      if (made !== null) {
        navigate(to.allocation(made, pressed));
        return;
      }
      setRefused({ wargame, problem, error: failed instanceof ApiError ? failed : new ApiError(0, [{ path: "", code: "network" }]) });
    } finally {
      if (currentOpening()?.stop === stop) setRangeOpening(null);
    }
  };

  return (
    <Stack gap="lg">
      {catalogue.wargames
        .map((group) => (
          <Group key={group.wargame}>
            <TargetHead eyebrow={t("home.target")} title={wargameName(group.wargame)} text={wargameLead(group.wargame) || undefined}
              tag={wargameHost(group.wargame) ? <Badge mono>{wargameHost(group.wargame)}</Badge> : undefined} />
            <Group>
              <Tiles>
                <Tile icon={pvpTileLook.icon} tone={pvpTileLook.tone} title={t("matchup.pvp")} onOpen={opening === null ? () => void openRange(group.wargame) : undefined}
                  action={<Button tone="primary" small busy={opening === group.wargame} disabled={opening !== null && opening !== group.wargame}
                    onClick={() => void openRange(group.wargame)}>{t("home.open_range")}</Button>} />
                {group.rounds.map((problem) => (
                  <Tile key={problem.id} icon={sideTileLook(problem.side).icon} tone={sideTileLook(problem.side).tone} label={problemLabel(problem)} title={problem.title}
                    onOpen={opening === null ? () => void openRange(problem.wargame, problem) : undefined}
                    action={<Button tone="primary" small busy={opening === String(problem.id)} disabled={opening !== null && opening !== String(problem.id)}
                      onClick={() => void openRange(problem.wargame, problem)}>{t("home.open_range")}</Button>} />
                ))}
              </Tiles>
              {under?.waiting && under.wargame === group.wargame && <InView when={under.key}><Loading>{t("home.range_wait", { seconds: waitedFor })}</Loading></InView>}
              {refused?.wargame === group.wargame && (
                <InView when={refused}>
                  {holding !== null
                    ? <ReturnFirst range={held.find((range) => range.allocation === holding)} onReturn={() => void openRange(refused.wargame, refused.problem, holding)} />
                    : <ErrorNotice error={refused.error} />}
                </InView>
              )}
            </Group>
          </Group>
        ))}
    </Stack>
  );
}

function problemLabel(problem: Problem): string {
  return problem.matchups.map((matchup) => tFor("matchup", matchup)).join(", ");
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

export function Home(_props: PageProps) {
  const problems = useResource("/api/problems/", {});
  const wargames = useResource("/api/wargames/", {});
  rememberWargames(wargames.data);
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
  const catalogue = useMemo(() => catalogueOf(wargames.data, problems.data), [wargames.data, problems.data]);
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
    <AppPage title={t("page.home")}>
      <Hero title={t("brand")} lead={[t("brand.full")]} art />
      <PageBody>
        <Stack gap="lg">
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
          <Section title={t("home.problems")} large>
            <ErrorNotice error={problems.error ?? wargames.error} />
            {problems.loading && !problems.data && <Loading>{t("common.loading")}</Loading>}
            <ProblemTiles catalogue={catalogue} held={heldRanges.data ?? []} />
          </Section>
          {(records.error || (records.data ?? []).length > 0) && (
            <Section title={t("home.past")}>
              <ErrorNotice error={records.error} />
              {records.data && <Past records={latestFirst(records.data)} />}
            </Section>
          )}
        </Stack>
      </PageBody>
    </AppPage>
  );
}
