import { useEffect, useMemo, useState } from "preact/hooks";
import { api, ApiError, openAllocation, type Schemas } from "../api/client";
import { useAction, useResource, useSession } from "../api/hooks";
import { to } from "../links";
import type { PageProps } from "../routes";
import { navigate } from "../router";
import { AppPage } from "../shell/AppPage";
import { t, tFor } from "../strings";
import {
  Badge, Button, Card, ErrorNotice, Group, GroupHead, Hero, InView, ListRow, Loading, Notice, PageBody, Section, Stack, Table, TargetHead, Text,
  Tile, Tiles, phaseTone, pvpTileLook, sideTileLook, type Column,
} from "../ui";
import { rangeAskOf } from "./rangeAsk";
import { botRoundProblems, endReasonText, problemOrNone, roundTitle } from "./roundText";
import { wargameHost, wargameLead, wargameName } from "../wargame";

type Problem = Schemas["LearnerProblemSummary"];
type Wargame = Schemas["LearnerWargame"];
type RoundLine = Schemas["RoundLine"];
type Side = Schemas["PlayerSideEnum"];
type HeldRange = Schemas["AllocationShown"];

const sideLabel = (side: string) => tFor("side", side);

export interface Catalogue {
  wargames: Array<{ wargame: string; rounds: Problem[] }>;
}

function catalogueOf(wargames: Wargame[] | undefined, problems: Problem[] | undefined): Catalogue {
  const rounds = botRoundProblems(problems ?? []);
  const order = (wargames ?? []).map((wargame) => wargame.id);
  for (const problem of rounds) if (!order.includes(problem.wargame)) order.push(problem.wargame);
  return {
    wargames: order.map((wargame) => ({ wargame, rounds: rounds.filter((problem) => problem.wargame === wargame) })),
  };
}

export function roundTiles(group: Catalogue["wargames"][number]): number {
  return group.rounds.length + 1;
}

export function roundTileCount(catalogue: Catalogue): number {
  return catalogue.wargames.reduce((sum, group) => sum + roundTiles(group), 0);
}

export function mySides(line: RoundLine, username: string | undefined): Side[] {
  if (!username) return [];
  return line.players.filter((player) => player.client === "human" && player.username === username).map((player) => player.side);
}

function openSides(line: RoundLine): Side[] {
  return line.players.filter((player) => player.client === "human" && player.username === null).map((player) => player.side);
}

export function seatedNames(line: RoundLine): string {
  return line.players.filter((player) => player.client === "human" && player.username)
    .map((player) => `${sideLabel(player.side)} ${player.username}`).join(" · ");
}

function MyPlayers({ rounds, held }: { rounds: RoundLine[]; held: HeldRange[] }) {
  const username = useSession().me?.user;
  if (!rounds.length && !held.length) return null;
  return (
    <Card list>
      {held.map((range) => (
        <ListRow key={`a${range.allocation}`} id={t("allocation.name", { allocation: range.allocation })} href={to.allocation(range.allocation, rangeAskOf(range.allocation))}
          main={<><Text tone="heading">{wargameName(range.wargame)}</Text><Text tone="muted" small>{t("home.held_range")}</Text></>}
          side={<Button tone="ghost" small href={to.allocation(range.allocation, rangeAskOf(range.allocation))}>{t("home.held_range.back")}</Button>} />
      ))}
      {rounds.map((line) => {
        const sides = mySides(line, username);
        return (
          <ListRow key={`r${line.round}`} id={t("round.name", { round: line.round })} href={sides[0] ? to.player(line.round, sides[0]) : to.result(line.round)}
            main={<><Text tone="heading">{roundTitle(line)}</Text><Text tone="muted" small>{tFor("matchup", line.matchup)}</Text></>}
            side={<>
              <Badge tone={phaseTone(line.phase)}>{tFor("phase", line.phase)}</Badge>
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
    if (joined) navigate(to.player(round, joined.side));
  };
  return (
    <Stack gap="sm">
      <ErrorNotice error={join.error} />
      <Card list>
        {rounds.map((line) => (
          <ListRow key={line.round} id={t("round.name", { round: line.round })}
            main={<><Text tone="heading">{roundTitle(line)}</Text><Text tone="muted" small>{tFor("matchup", line.matchup)}</Text>{seatedNames(line) && <Text small>{seatedNames(line)}</Text>}</>}
            side={openSides(line).map((side) => (
              <Button key={side} tone="primary" small busy={join.busy} onClick={() => void take(line.round, side)}>{t("home.join_side", { side: sideLabel(side) })}</Button>
            ))} />
        ))}
      </Card>
    </Stack>
  );
}

interface RangeOpening {
  key: string;
  wargame: string;
  waiting: boolean;
  stop: AbortController;
}

let rangeOpening: RangeOpening | null = null;
const rangeOpeningSeen = new Set<() => void>();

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
  return !(failed instanceof ApiError) || failed.status === 0 || failed.status >= 500;
}

async function rangeMadeFor(wargame: string): Promise<number | null> {
  try {
    const held = await api.get("/api/allocations/", {});
    return held.find((range) => range.wargame === wargame && range.closed === null)?.allocation ?? null;
  } catch {
    return null;
  }
}

export function ProblemTiles({ catalogue }: { catalogue: Catalogue }) {
  const under = useRangeOpening();
  const opening = under?.key ?? null;
  const waiting = under?.waiting ? under.wargame : null;
  const [openError, setOpenError] = useState<{ wargame: string; error: ApiError } | undefined>(undefined);
  const openRange = async (wargame: string, problem?: number) => {
    if (rangeOpening !== null) return;
    const stop = new AbortController();
    const mine: RangeOpening = { key: problem ? String(problem) : wargame, wargame, waiting: false, stop };
    setRangeOpening(mine);
    setOpenError(undefined);
    try {
      const allocation = await openAllocation(wargame, {
        signal: stop.signal,
        onWaiting: () => {
          const now = currentOpening();
          if (now?.stop === stop && !now.waiting) setRangeOpening({ ...now, waiting: true });
        },
      });
      navigate(to.allocation(allocation.allocation, { problem }));
    } catch (failed) {
      if (stop.signal.aborted) return;
      const made = answerLost(failed) ? await rangeMadeFor(wargame) : null;
      if (made !== null) {
        navigate(to.allocation(made, { problem }));
        return;
      }
      setOpenError({ wargame, error: failed instanceof ApiError ? failed : new ApiError(0, [{ path: "", code: "network" }]) });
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
              <GroupHead title={t("home.rounds_title")} sub={t("home.rounds_count", { n: roundTiles(group) })} />
              <Tiles>
                <Tile icon={pvpTileLook.icon} tone={pvpTileLook.tone} label={t("matchup.pvp")} title={t("home.pvp_title")} text={t("home.pvp_lead")}
                  action={<Button tone="primary" small busy={opening === group.wargame} disabled={opening !== null && opening !== group.wargame}
                    onClick={() => void openRange(group.wargame)}>{t("home.open_range")}</Button>} />
                {group.rounds.map((problem) => (
                  <Tile key={problem.id} icon={sideTileLook(problem.side).icon} tone={sideTileLook(problem.side).tone} label={problemLabel(problem)} title={problem.title} text={problem.summary}
                    foot={<Badge>{sideLabel(problem.side)}</Badge>}
                    action={<Button tone="primary" small busy={opening === String(problem.id)} disabled={opening !== null && opening !== String(problem.id)}
                      onClick={() => void openRange(problem.wargame, problem.id)}>{t("home.open_range")}</Button>} />
                ))}
              </Tiles>
              {openError?.wargame === group.wargame && <InView when={openError}><ErrorNotice error={openError.error} /></InView>}
              {waiting === group.wargame && (
                <InView when={waiting}>
                  <Notice tone="info" title={t("home.waiting_range")}
                    action={<Button small onClick={() => under?.stop.abort()}>{t("home.waiting_range.stop")}</Button>}>
                    {t("home.waiting_range.reason", { wargame: wargameName(waiting) })}
                  </Notice>
                </InView>
              )}
            </Group>
          </Group>
        ))}
    </Stack>
  );
}

function problemLabel(problem: Problem): string {
  return problem.matchups.map((matchup) => tFor("matchup", matchup)).join(" · ");
}

type RecordLine = Schemas["RecordLine"];

export const HOME_PAST_RECORDS = 10;

export function latestFirst(records: RecordLine[]): RecordLine[] {
  return [...records].sort((one, other) => other.round_number - one.round_number);
}

function Past({ records }: { records: RecordLine[] }) {
  const columns: Column<RecordLine>[] = [
    { key: "name", label: t("col.round"), kind: "strong", cell: (line) => t("round.name", { round: line.round_number }) },
    { key: "wargame", label: t("col.wargame"), kind: "nowrap", cell: (line) => (line.wargame ? wargameName(line.wargame) : "—") },
    { key: "problem", label: t("col.problem"), kind: "wrap", cell: problemOrNone },
    {
      key: "result", label: t("col.result"), kind: "nowrap",
      cell: (line) => (line.incomplete ? <Badge tone="warn">{t("records.incomplete")}</Badge> : endReasonText(line)),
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
  const mineRounds = useResource("/api/rounds/", { query: { mine: true } });
  const heldRanges = useResource("/api/allocations/", {});
  const joinable = useResource("/api/rounds/", { query: { state: "joinable" } });
  const records = useResource("/api/records/", { query: { limit: HOME_PAST_RECORDS } });

  const catalogue = useMemo(() => catalogueOf(wargames.data, problems.data), [wargames.data, problems.data]);
  const stats = [
    { value: roundTileCount(catalogue), label: t("home.rounds_title") },
    { value: catalogue.wargames.length, label: t("home.stat.wargames") },
  ];
  const roundsMine = mineRounds.data ?? [];
  const roundsOpen = roundsMine.filter((line) => line.phase !== "ended").sort((one, other) => other.round - one.round);
  const mineIds = new Set(roundsMine.map((line) => line.round));
  const joinableShown = (joinable.data ?? []).filter((line) => !mineIds.has(line.round) && openSides(line).length > 0).sort((one, other) => other.round - one.round);

  return (
    <AppPage title={t("page.home")}>
      <Hero title={t("brand")} stats={problems.data ? stats : []} art />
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
            {wargames.data && !catalogue.wargames.length && <Text tone="muted">{t("home.problems_none")}</Text>}
            <ProblemTiles catalogue={catalogue} />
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
