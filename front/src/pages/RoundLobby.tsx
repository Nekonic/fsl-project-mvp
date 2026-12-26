import type { ComponentChildren } from "preact";
import { useEffect, useRef, useState } from "preact/hooks";
import { ApiError, discardRound, type Schemas } from "../api/client";
import { watchAllocation } from "../api/watch";
import { holdAllocation } from "../api/follow";
import { useServerNow } from "../api/serverClock";
import { useAction, useResource, useSession } from "../api/hooks";
import { to } from "../links";
import type { PageProps } from "../routes";
import { navigate, setSearch, usePlace } from "../router";
import { AppPage } from "../shell/AppPage";
import { botRunText } from "../botRun";
import { minutesSeconds, ro } from "../format";
import { t, tFor } from "../strings";
import {
  Badge, Button, Card, Choices, ConfirmButton, Columns, ErrorNotice, Form, Hero, InView, Loading, Notice, PageBody,
  Parts, Row, Section, Stack, Table, Task, Text, Tile, Tiles, phaseWordTone, problemTileLook, type Column,
} from "../ui";
import { ProblemText } from "../panes/Brief";
import { ELAPSED_TICK_MS, useSecondsWhile } from "../elapsed";
import { rememberAllocation, rememberRoundLine } from "../roundMemory";
import { rangeAskOf, rememberRangeAsk } from "./rangeAsk";
import { BOT_RUN_TOLD, forgetPressed, notePressed, readRoundAhead, StartingFor } from "../console/RoundHeader";
import { BotTokens, RoundByHand, SIDES, stepLabel, stepsOf, type BotToken } from "./RoundByHand";
import { closeWarningOf, problemOrNone } from "./roundText";
import { MATCHUPS, type Matchup } from "../matchups";
import { wargameAbout, wargameHasCustomers, wargameHost, wargameLead, wargameName } from "../wargame";

type Allocation = Schemas["AllocationDetail"];
type RoundLine = Schemas["RoundLine"];
type PlayerLine = Schemas["PlayerLine"];
type Side = Schemas["PlayerSideEnum"];
type StepLine = Schemas["StepLine"];
type Problem = Schemas["LearnerProblemSummary"];

const ROUND_KINDS_THAT_CHANGE = ["player.joined", "round.starting", "round.start_refused", "round.started", "round.ended", BOT_RUN_TOLD];

function playerOf(line: RoundLine, side: Side): PlayerLine | undefined {
  return line.players.find((player) => player.side === side);
}

export function seatOfUser(line: RoundLine, username: string | undefined): Side | undefined {
  return seatsOfUser(line, username)[0];
}

function seatsOfUser(line: RoundLine, username: string | undefined): Side[] {
  if (!username) return [];
  return line.players.filter((player) => player.client !== "bot" && player.username === username).map((player) => player.side);
}

function consoleButtons(round: number, sides: Side[]) {
  return sides.map((side, index) => (
    <Button key={side} tone={index === 0 ? "primary" : undefined} small href={to.player(round, side)}>{t(side === "attack" ? "page.attack" : "page.defence")}</Button>
  ));
}

interface PlayerCellProps {
  line: RoundLine;
  side: Side;
  seated: boolean;
  joining: boolean;
  onJoin: (round: number, side: Side) => void;
}

function openSeat(line: RoundLine): boolean {
  return line.players.some((player) => player.client === "human" && player.username === null);
}

export function awaitedSeat(line: RoundLine): Side | undefined {
  if (line.phase !== "created") return undefined;
  return line.players.find((player) => player.client === "human" && player.username === null)?.side;
}

function sameAsRoundEnd(line: RoundLine, player: PlayerLine): boolean {
  return line.phase === "ended" && player.bot_run === "finished" && typeof player.left_of_round_s !== "number";
}

function PlayerCell({ line, side, seated, joining, onJoin }: PlayerCellProps) {
  const player = playerOf(line, side);
  if (!player) return null;
  if (player.client === "bot") {
    return (
      <Stack gap="sm">
        <Text strong tone="heading">{player.step ? t("lobby.player.step", { step: tFor("bot_step", player.step) }) : t("lobby.player.bot")}</Text>
        {!player.step && <Text mono small>{player.bot_name}</Text>}
        {player.bot_run && !sameAsRoundEnd(line, player) && <Text small>{botRunText(player, line.phase)}</Text>}
      </Stack>
    );
  }
  if (player.username !== null) {
    return (
      <Text strong mono tone="heading">{player.username}</Text>
    );
  }
  if (line.phase !== "created") return null;
  if (seated) return null;
  return <Button tone="ghost" small busy={joining} onClick={() => onJoin(line.round, side)}>{t("home.join_side", { side: tFor("side", side), ro: ro(tFor("side", side)) })}</Button>;
}

function useRoundStart(onChanged: () => void) {
  const start = useAction("post", "/api/rounds/{round_id}/start/");
  const [starting, setStarting] = useState<number | null>(null);
  const shown = useRef(true);
  useEffect(() => () => { shown.current = false; }, []);
  const run = async (round: number, mine: Side | undefined) => {
    setStarting(round);
    notePressed(round);
    if (!await start.run({ params: { round_id: round } })) {
      setStarting(null);
      forgetPressed(round);
      onChanged();
      return;
    }
    if (mine) await readRoundAhead(round, true, mine);
    if (!shown.current) return;
    if (mine) navigate(to.player(round, mine), true);
    else onChanged();
  };
  return { run, starting, settled: () => setStarting(null), busy: start.busy, error: start.error, reset: start.reset };
}

type RoundStart = ReturnType<typeof useRoundStart>;

interface RoundsProps {
  allocation: Allocation;
  closing: boolean;
  fresh: number | null;
  start: RoundStart;
  onChanged: () => void;
}

function Rounds({ allocation, closing, fresh, start, onChanged }: RoundsProps) {
  const username = useSession().me?.user;
  const join = useAction("post", "/api/rounds/{round_id}/players/{side}/join/");
  const end = useAction("post", "/api/rounds/{round_id}/end/");
  const [discardError, setDiscardError] = useState<ApiError | undefined>(undefined);
  const forgetRefusal = () => {
    for (const action of [join, start, end]) action.reset();
    setDiscardError(undefined);
  };
  const joinPlayer = async (round: number, side: Side) => {
    forgetRefusal();
    if (await join.run({ params: { round_id: String(round), side } })) onChanged();
  };
  const startRound = (line: RoundLine) => {
    forgetRefusal();
    void start.run(line.round, seatOfUser(line, username));
  };
  const openSeats = allocation.rounds.filter((line) => line.phase !== "ended")
    .map((line) => `${line.round}:${seatOfUser(line, username) ?? ""}`).filter((seat) => !seat.endsWith(":")).join(",");
  useEffect(() => {
    for (const seat of openSeats.split(",").filter(Boolean)) {
      const [id, side] = seat.split(":");
      void readRoundAhead(Number(id), false, side === "attack" || side === "defence" ? side : undefined);
    }
  }, [openSeats]);
  const stillCreated = allocation.rounds.some((line) => line.round === start.starting && line.phase === "created");
  useEffect(() => {
    if (start.starting !== null && !start.busy && !stillCreated) start.settled();
  }, [start.starting, start.busy, stillCreated]);
  const startingShown = (line: RoundLine) => line.phase === "created" && start.starting === line.round;
  const endRound = async (round: number) => {
    forgetRefusal();
    if (await end.run({ params: { round_id: round } })) onChanged();
  };
  const [discarding, setDiscarding] = useState<number | null>(null);
  const discard = async (round: number) => {
    setDiscarding(round);
    forgetRefusal();
    try {
      await discardRound(round);
      onChanged();
    } catch (failed) {
      setDiscardError(failed instanceof ApiError ? failed : new ApiError(0, [{ path: "", code: "network" }]));
    } finally {
      setDiscarding(null);
    }
  };
  const closed = allocation.closed !== null;
  const shownPhase = (line: RoundLine) => {
    if (closing && line.phase !== "ended") return "ending";
    if (startingShown(line)) return "starting";
    return (line.phase === "running" || line.phase === "ended") && line.ending ? "ending" : line.phase;
  };

  const phaseText = (line: RoundLine) => {
    const awaited = shownPhase(line) === "created" ? awaitedSeat(line) : undefined;
    return awaited ? t("lobby.awaiting_seat", { seat: t(`col.${awaited}_player`) }) : tFor("phase", shownPhase(line));
  };

  const columns: Column<RoundLine>[] = [
    { key: "round", label: t("col.round"), kind: "strong", cell: (line) => String(line.round) },
    ...(allocation.rounds.some((line) => line.problem_title) ? [{ key: "problem", label: t("col.problem"), kind: "nowrap" as const, cell: problemOrNone }] : []),
    { key: "matchup", label: t("col.matchup"), kind: "nowrap", cell: (line) => tFor("matchup", line.matchup) },
    ...SIDES.map((side): Column<RoundLine> => ({
      key: side, label: t(`col.${side}_player`),
      cell: (line) => <PlayerCell line={line} side={side} seated={seatOfUser(line, username) !== undefined} joining={join.busy} onJoin={(round, chosen) => void joinPlayer(round, chosen)} />,
    })),
    { key: "phase", label: t("col.state"), cell: (line) => <Text tone={phaseWordTone(shownPhase(line))}>{phaseText(line)}</Text> },
    {
      key: "act", label: "", kind: "end",
      cell: (line) => {
        if (closing && line.phase !== "ended") return null;
        if (line.phase === "created" && startingShown(line)) return <StartingFor round={line.round} />;
        if (line.phase === "created") {
          const mine = seatsOfUser(line, username);
          const seatsFilled = !openSeat(line);
          return (
            <Row>
              {seatsFilled && <Button tone="primary" small busy={start.busy} disabled={closed || !allocation.ready} onClick={() => startRound(line)}>{t("lobby.start")}</Button>}
              {seatsFilled && !start.busy && mine.map((side) => <Button key={side} small href={to.player(line.round, side)}>{t(side === "attack" ? "page.attack" : "page.defence")}</Button>)}
              {!start.busy && <ConfirmButton small busy={discarding === line.round} disabled={closed} confirm={t("lobby.discard_confirm")} onConfirm={() => void discard(line.round)}>{t("lobby.discard")}</ConfirmButton>}
            </Row>
          );
        }
        if (line.phase === "running" || line.phase === "starting") {
          return (
            <Row>
              {consoleButtons(line.round, seatsOfUser(line, username))}
              {line.phase === "starting" && <StartingFor round={line.round} since={line.starting_since} />}
              {!line.ending && <ConfirmButton small busy={end.busy} disabled={line.phase === "starting"} confirm={t("lobby.end_confirm")} onConfirm={() => void endRound(line.round)}>{t("lobby.end")}</ConfirmButton>}
            </Row>
          );
        }
        return <Button tone="link" small href={to.result(line.round)}>{t("round.see_result")}</Button>;
      },
    },
  ];

  const freshShown = fresh !== null && allocation.rounds.some((line) => line.round === fresh) ? fresh : null;
  const refused = join.error ?? start.error ?? end.error ?? discardError;
  return (
    <InView when={freshShown}>
      <Task title={t("lobby.rounds")}>
        <Stack>
          <InView when={refused}><ErrorNotice error={refused} /></InView>
          <Table columns={columns} rows={allocation.rounds} rowKey={(line) => line.round} />
        </Stack>
      </Task>
    </InView>
  );
}

type Mode = "pvp" | "agent" | "sandbox";

const FIRST_MATCHUP: Matchup = "def_vs_bot";
const MODES: Array<{ value: Mode; label: string }> = [
  { value: "pvp", label: tFor("matchup", "pvp") },
  { value: "agent", label: t("lobby.player.bot") },
  { value: "sandbox", label: tFor("matchup", "sandbox") },
];
const SEAT_AGAINST_AGENT: Partial<Record<Matchup, Side>> = { def_vs_bot: "defence", atk_vs_bot: "attack" };

function againstAgent(seat: Side): Matchup {
  return seat === "attack" ? "atk_vs_bot" : "def_vs_bot";
}

function otherSide(side: Side): Side {
  return side === "attack" ? "defence" : "attack";
}

interface Seats {
  named: Record<Side, string>;
  seat: Side;
}

function seatsAsked(matchup: Matchup, search: URLSearchParams, me: string): Seats {
  const named = { attack: search.get("attack") ?? "", defence: search.get("defence") ?? "" };
  const seat = SEAT_AGAINST_AGENT[matchup] ?? SIDES.find((side) => me && named[side] === me) ?? (named.attack && !named.defence ? "defence" : "attack");
  return { named, seat };
}

interface WhatIsPlayedProps {
  matchup: Matchup;
  problem: number | null;
  title: Problem | undefined;
  wargame: string;
  children?: ComponentChildren;
}

function WhatIsPlayed({ matchup, problem, title, wargame, children }: WhatIsPlayedProps) {
  const read = useResource("/api/problems/{problem_id}/", problem ? { params: { problem_id: problem } } : null);
  const defended = matchup !== "atk_vs_bot";
  const rules = [
    defended && title?.sets_rule_engine !== true && t("lobby.engine_rule"),
    defended && wargameHasCustomers(wargame) && t("lobby.mistake_rule"),
  ].filter(Boolean);
  return (
    <Card pad="md">
      <Stack>
        {problem
          ? (read.data?.id === problem ? <ProblemText problem={read.data} /> : read.error ? <ErrorNotice error={read.error} /> : <Loading>{t("common.loading")}</Loading>)
          : <ProblemText problem={{ title: wargameName(wargame), summary: wargameLead(wargame), body: wargameAbout(wargame) }} />}
        {rules.length > 0 && (
          <Stack gap="sm">
            <Text strong tone="heading">{t("lobby.rules")}</Text>
            {rules.map((rule) => <Text key={String(rule)}>{rule}</Text>)}
          </Stack>
        )}
        {children}
      </Stack>
    </Card>
  );
}

function RoundFacts({ allocation, attacks, problem }: { allocation: Allocation; attacks: boolean; problem: Problem | undefined }) {
  return (
    <>
      {allocation.objectives.length > 0 && (
        <Stack gap="sm">
          <Text strong tone="heading">{t(attacks ? "lobby.objectives" : "lobby.objectives.attacker")}</Text>
          {allocation.objectives.map((objective) => <Text key={objective.key}>{objective.name}</Text>)}
        </Stack>
      )}
      {typeof problem?.time_limit_s === "number" && (
        <Stack gap="sm">
          <Text strong tone="heading">{t("lobby.time_limit")}</Text>
          <Text>{t("lobby.expires_in", { minutes: Math.round(problem.time_limit_s / 60) })}</Text>
        </Stack>
      )}
    </>
  );
}

interface RoundFormProps {
  allocation: Allocation;
  matchup: Matchup;
  problem: Problem;
  steps: StepLine[];
  search: URLSearchParams;
  start: RoundStart;
  onRefused: () => void;
  onMade: (round: number) => void;
}

function RoundForm({ allocation, matchup, problem, steps, search, start, onRefused, onMade }: RoundFormProps) {
  const me = useSession().me?.user ?? "";
  const create = useAction("post", "/api/allocations/{allocation_id}/rounds/");
  const [made, setMade] = useState<number | null>(null);
  useEffect(() => setMade(null), [allocation]);
  const making = create.busy || made !== null;
  const makingFor = useSecondsWhile(making);

  const mode: Mode = matchup === "pvp" || matchup === "sandbox" ? matchup : "agent";
  const { named, seat } = seatsAsked(matchup, search, me);
  const seated = SIDES.some((side) => named[side] === me);
  const opponent = mode === "pvp" && seated ? named[otherSide(seat)] : "";
  const offered = mode === "agent" ? stepsOf(problem, steps) : [];
  const askedStep = search.get("step") ?? latestRound(allocation.rounds)?.players.find((player) => player.step)?.step;
  const step = offered.find((one) => one.id === askedStep)?.id ?? offered[0]?.id ?? "";
  const blocked = !allocation.ready || allocation.objective_fallen || (mode === "agent" && !step);

  const seatedOn = (side: Side) => ({ [side]: me, [otherSide(side)]: SIDES.map((one) => named[one]).find((name) => seated && name && name !== me) ?? null });
  const pickMode = (next: Mode) => setSearch(next === "pvp" ? { matchup: next, ...seatedOn(seat) } : { matchup: next === "agent" ? againstAgent(seat) : next });
  const pickSeat = (next: Side) => {
    if (mode === "agent") setSearch({ matchup: againstAgent(next) });
    else setSearch(seatedOn(next));
  };
  const submit = async () => {
    if (blocked || making) return;
    start.reset();
    const mine = { username: me };
    const facing = mode === "pvp" ? (opponent ? { username: opponent } : { open: true }) : { bot: { step } };
    const answered = await create.run({
      params: { allocation_id: allocation.allocation },
      body: {
        problem: problem.id, matchup,
        players: mode === "sandbox" ? { attack: mine, defence: mine } : { [seat]: mine, [otherSide(seat)]: facing },
      },
    });
    if (!answered) {
      onRefused();
      return;
    }
    setMade(answered.round);
    if (mode === "pvp") onMade(answered.round);
    else await start.run(answered.round, mode === "sandbox" ? "attack" : seat);
  };

  return (
    <Form onSubmit={() => void submit()}>
      <Card pad="md">
        <Stack>
          <Stack gap="sm">
            <Text strong tone="heading">{t("col.matchup")}</Text>
            <Choices name="mode" inline value={mode} onValue={(next) => pickMode(next as Mode)} options={MODES} />
          </Stack>
          {mode !== "sandbox" && (
            <Stack gap="sm">
              <Text strong tone="heading">{t("col.role")}</Text>
              <Choices name="seat" inline value={seat} onValue={(next) => pickSeat(next as Side)} options={SIDES.map((one) => ({ value: one, label: tFor("side", one) }))} />
            </Stack>
          )}
          {opponent && (
            <Row>
              <Text strong tone="heading">{t("round.opponent")}</Text>
              <Text mono>{opponent}</Text>
              <Button small onClick={() => setSearch({ [otherSide(seat)]: null })}>{t("lobby.player_kind.open")}</Button>
            </Row>
          )}
          {offered.length > 0 && (
            <Stack gap="sm">
              <Text strong tone="heading">{t("lobby.step")}</Text>
              <Choices name="step" value={step} onValue={(next) => setSearch({ step: next })} options={offered.map((one) => ({ value: one.id, label: stepLabel(one, seat === "attack" ? "defence" : "attack", "choice-line") }))} />
            </Stack>
          )}
          <ErrorNotice error={create.error} />
          {allocation.objective_fallen && <Text>{t("error.objective_fallen")}</Text>}
          <Button tone="primary" block type="submit" busy={making} disabled={blocked}>
            {matchup === "pvp"
              ? (making ? t("lobby.creating_elapsed", { seconds: makingFor }) : t("lobby.create_submit"))
              : (making ? t("lobby.starting_elapsed", { seconds: makingFor }) : t("lobby.start"))}
          </Button>
        </Stack>
      </Card>
    </Form>
  );
}

function PlayedChoice({ problems }: { problems: Problem[] }) {
  return (
    <Section title={t("home.problems")}>
      <Tiles>
        {problems.map((problem) => {
          const pick = () => setSearch({ problem: String(problem.id) });
          return (
            <Tile key={problem.id} icon={problemTileLook.icon} tone={problemTileLook.tone} title={problem.title} onOpen={pick}
              action={<Button tone="primary" small onClick={pick}>{t("lobby.pick")}</Button>} />
          );
        })}
      </Tiles>
    </Section>
  );
}

export const EXPIRY_TICK_MS = 15_000;
export const REREAD_AFTER_MS = 3_000;
const BUILD_FAILED = "range_build_failed";

export function minutesUntil(at: string, now: number): number {
  return Math.max(0, Math.ceil((Date.parse(at) - now) / 60_000));
}

function laterOf(read: string, heard: string | null): string {
  return heard && Date.parse(heard) > Date.parse(read) ? heard : read;
}

function useMinutesLeft(at: string | null | undefined): number | null {
  const now = useServerNow(Boolean(at), EXPIRY_TICK_MS);
  return at ? minutesUntil(at, now) : null;
}

export function latestRound(rounds: RoundLine[]): RoundLine | undefined {
  return rounds.reduce<RoundLine | undefined>((latest, line) => (!latest || line.round > latest.round ? line : latest), undefined);
}

export function RoundLobby({ params }: PageProps) {
  const allocationId = Number(params.allocation);
  const me = useSession().me;
  const staff = Boolean(me?.is_staff);
  const [liveRound, setLiveRound] = useState<number | null>(null);
  const [fresh, setFresh] = useState<number | null>(null);
  const [issued, setIssued] = useState<{ round: number; tokens: BotToken[] } | null>(null);
  const allocation = useResource("/api/allocations/{allocation_id}/", { params: { allocation_id: allocationId } }, {
    refreshOn: liveRound ? { round: liveRound, kinds: ROUND_KINDS_THAT_CHANGE } : undefined,
  });
  rememberAllocation(allocation.data);
  for (const line of allocation.data?.rounds ?? []) rememberRoundLine({ ...line, allocation: allocationId, operated: true });
  const problems = useResource("/api/problems/", {});
  const listed = problems.data?.filter((one): one is Problem => "bot_steps" in one);
  const steps = useResource("/api/bot-steps/", {});
  const search = usePlace().search;
  const lastRound = latestRound(allocation.data?.rounds ?? []);
  const liveLine = allocation.data?.rounds.find((line) => line.phase !== "ended");
  const [remembered] = useState(() => rangeAskOf(allocationId));
  const inAddress = Boolean(search.get("problem") || search.get("matchup"));
  const [asked, matchupAsked] = liveLine ? [liveLine.problem, liveLine.matchup]
    : inAddress ? [Number(search.get("problem")) || null, search.get("matchup")]
      : lastRound ? [lastRound.problem, lastRound.matchup] : [remembered.problem ?? null, remembered.matchup];
  const askedMatchup = MATCHUPS.find((one) => one === matchupAsked) ?? null;
  const askKnown = allocation.data !== undefined && !liveLine;
  useEffect(() => {
    if (!askKnown || inAddress || !askedMatchup) return;
    setSearch({ matchup: askedMatchup, problem: asked ? String(asked) : null });
  }, [askKnown, askedMatchup, asked, inAddress]);
  const draftAsked = staff && asked !== null && listed !== undefined && !listed.some((one) => one.id === asked);
  const draftRead = useResource("/api/problems/{problem_id}/", draftAsked && asked !== null ? { params: { problem_id: asked } } : null);
  const offeredProblems = !draftAsked ? listed : draftRead.data ? [...(listed ?? []), draftRead.data] : draftRead.error ? listed : undefined;
  const fitting = (offeredProblems ?? []).filter((one) => one.wargame === allocation.data?.wargame);
  const problem = fitting.find((one) => one.id === asked) ?? (liveLine || fitting.length !== 1 ? undefined : fitting[0]);
  const matchup = liveLine ? askedMatchup : problem ? askedMatchup ?? FIRST_MATCHUP : null;
  useEffect(() => rememberRangeAsk(allocationId, { problem: problem?.id ?? asked, matchup: matchup ?? undefined }), [allocationId, problem?.id, asked, matchup]);
  const start = useRoundStart(allocation.reload);
  const close = useAction("post", "/api/allocations/{allocation_id}/close/");
  const shown = allocation.data;
  const live = liveLine?.round ?? null;
  const closeWarning = closeWarningOf(shown?.rounds ?? []);

  const open = shown !== undefined && shown.closed === null;

  useEffect(() => setLiveRound(live), [live]);
  const [held, setHeld] = useState<{ allocation: number; until: string } | null>(null);
  const rereadAllocation = allocation.reload;
  useEffect(
    () => (open ? holdAllocation(allocationId, (until) => setHeld({ allocation: allocationId, until }), rereadAllocation) : undefined),
    [open, shown?.ready, allocationId, rereadAllocation],
  );

  const [returning, setReturning] = useState(false);
  useEffect(() => {
    if (returning && shown?.closed) navigate(to.home(), true);
  }, [returning, shown?.closed]);
  const stillOpenAfterReturn = returning && !close.busy && shown?.closed === null && close.error?.has("timeout") === true;
  const awaitingRange = open && (!shown.ready || stillOpenAfterReturn);
  useEffect(() => (awaitingRange ? watchAllocation(allocationId, rereadAllocation) : undefined), [awaitingRange, allocationId, rereadAllocation]);
  const lostRead = open ? allocation.error : undefined;
  useEffect(() => {
    if (!lostRead) return undefined;
    const again = setTimeout(rereadAllocation, REREAD_AFTER_MS);
    return () => clearTimeout(again);
  }, [lostRead, rereadAllocation]);
  const giveBack = async () => {
    setReturning(true);
    if (await close.run({ params: { allocation_id: allocationId } })) navigate(to.home(), true);
    else allocation.reload();
  };
  const heldUntil = held?.allocation === allocationId ? held.until : null;
  const minutesLeft = useMinutesLeft(shown?.closed === null ? laterOf(shown.expires_at, heldUntil) : null);

  const name = t("allocation.name", { allocation: allocationId });
  const closing = close.busy && shown?.closed === null;
  const closingFor = useSecondsWhile(closing);
  const building = shown !== undefined && shown.closed === null && !shown.ready;
  const buildNow = useServerNow(building, ELAPSED_TICK_MS);
  const buildingFor = building ? Math.max(0, Math.floor((buildNow - Date.parse(shown.opened)) / 1000)) : 0;
  const state = building ? <Badge tone="warn">{t("lobby.preparing_elapsed", { elapsed: minutesSeconds(buildingFor) })}</Badge> : null;
  const buildFailed = shown?.closed_reason === BUILD_FAILED;
  const closedWord = shown && shown.closed !== null ? t("lobby.closed") : "";
  const facts = shown
    ? [
      ...(minutesLeft !== null ? [{ value: t("lobby.expires_in", { minutes: minutesLeft }), label: t("lobby.expires") }] : []),
    ]
    : [];

  const askSettled = offeredProblems !== undefined || problems.error !== undefined || matchup !== null;
  const title = !shown ? name : liveLine?.problem_title ?? problem?.title ?? (askSettled ? wargameName(shown.wargame) : "\u00a0");
  const titledByProblem = Boolean(shown) && title !== wargameName(shown!.wargame) && askSettled;
  const lead = shown ? [titledByProblem ? wargameName(shown.wargame) : matchup && tFor("matchup", matchup), wargameHost(shown.wargame), closedWord].filter(Boolean) : [];
  const rounds = shown && shown.rounds.length > 0
    ? <Rounds allocation={shown} closing={closing} fresh={fresh} start={start} onChanged={allocation.reload} />
    : null;

  return (
    <AppPage title={name} crumbs={[{ label: name }]}>
      <Hero title={title} badge={state}
        lead={lead.length ? [<Parts items={lead} />] : []}
        facts={facts}
        actions={shown && shown.closed === null
          ? <ConfirmButton busy={close.busy} confirm={t("lobby.close_confirm")} warning={closeWarning} onConfirm={() => void giveBack()}>{closing ? t("lobby.closing_elapsed", { seconds: closingFor }) : t("lobby.close")}</ConfirmButton>
          : undefined} />
      <PageBody>
        <Stack>
          <ErrorNotice error={allocation.error ?? close.error} />
          {open && <ErrorNotice error={problems.error ?? steps.error} />}
          {buildFailed && <Notice tone="danger" title={t("lobby.build_failed")} />}
          {!shown && allocation.loading && <Loading>{t("common.loading")}</Loading>}
          {live !== null && rounds}
          {staff && issued && shown?.rounds.some((line) => line.round === issued.round) && <BotTokens tokens={issued.tokens} />}
          {open && askSettled && (matchup
            ? (
              <Columns>
                <WhatIsPlayed matchup={matchup} problem={problem?.id ?? null} title={problem} wargame={shown.wargame}>
                  {live === null && problem && (
                    <RoundFacts allocation={shown} attacks={matchup !== "sandbox" && seatsAsked(matchup, search, me?.user ?? "").seat === "attack"} problem={problem} />
                  )}
                </WhatIsPlayed>
                {live !== null || !problem
                  ? <Card pad="md"><Stack><RoundFacts allocation={shown} attacks={matchup === "atk_vs_bot"} problem={problem} /></Stack></Card>
                  : <RoundForm allocation={shown} matchup={matchup} problem={problem} steps={steps.data ?? []} search={search} start={start} onRefused={() => { problems.reload(); allocation.reload(); }}
                    onMade={(round) => { setFresh(round); allocation.reload(); }} />}
              </Columns>
            )
            : fitting.length > 0 ? <PlayedChoice problems={fitting} /> : offeredProblems && <Notice title={t("lobby.no_problem")} />)}
          {staff && open && live === null && offeredProblems && (
            <RoundByHand key={`${matchup}.${asked}`} allocation={shown} matchup={matchup ?? "pvp"} problem={problem?.id ?? null} problems={fitting} steps={steps.data ?? []} onRefused={allocation.reload}
              players={{ attack: search.get("attack") ?? "", defence: search.get("defence") ?? "" }}
              onMade={(made) => {
                setSearch({ matchup: made.matchup, problem: made.problem ? String(made.problem) : null });
                setFresh(made.round);
                setIssued(made);
                allocation.reload();
              }} />
          )}
          {live === null && rounds}
        </Stack>
      </PageBody>
    </AppPage>
  );
}
