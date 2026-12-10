import { useEffect, useState } from "preact/hooks";
import { ApiError, BUILD_WAIT_EVERY_MS, discardRound, waitForAllocation, type Schemas } from "../api/client";
import { followUntilStarted, holdAllocation } from "../api/follow";
import { useServerNow } from "../api/serverClock";
import { useAction, useResource, useSession } from "../api/hooks";
import { to } from "../links";
import type { PageProps } from "../routes";
import { navigate, setSearch, usePlace } from "../router";
import { AppPage } from "../shell/AppPage";
import { botRunText } from "../botRun";
import { minutesSeconds, ro } from "../format";
import { fieldErrors, t, tFor } from "../strings";
import {
  Badge, Button, Card, Choices, ConfirmButton, Code, Columns, ErrorNotice, Field, Form, Hero, Input, Label, Loading, Notice, PageBody,
  InView, Parts, Row, Select, Stack, Table, Task, Text, phaseWordTone, type Column, type Option,
} from "../ui";
import { ProblemText } from "../panes/Brief";
import { ELAPSED_TICK_MS, useSecondsWhile } from "../elapsed";
import { rememberAllocation, rememberRoundLine } from "../roundMemory";
import { rangeAskOf, rememberRangeAsk } from "./rangeAsk";
import { forgetPressed, notePressed, readRoundAhead, StartingFor } from "../console/RoundHeader";
import { botRoundProblems, closeWarningOf, playsTheWargame, problemOrNone } from "./roundText";
import { MATCHUPS, type Matchup } from "../matchups";
import { useWargameHost, wargameAbout, wargameName } from "../wargame";

type AllocationObjective = Schemas["RangeObjective"];
type Allocation = Schemas["AllocationDetail"];
type RoundLine = Schemas["RoundLine"];
type PlayerLine = Schemas["PlayerLine"];
type Side = Schemas["PlayerSideEnum"];
type PlayerKind = "user" | "bot" | "driven" | "open";
type PlayerAsk = Schemas["PlayerAskRequest"];
type StepLine = Schemas["StepLine"];
type Problem = Schemas["LearnerProblemSummary"];

const SIDES: Side[] = ["attack", "defence"];
const PLAYERS_FOR: Record<Matchup, Record<Side, "human" | "bot">> = {
  pvp: { attack: "human", defence: "human" },
  sandbox: { attack: "human", defence: "human" },
  def_vs_bot: { attack: "bot", defence: "human" },
  atk_vs_bot: { attack: "human", defence: "bot" },
};
const INLINE_PATHS = ["problem", "matchup", ...SIDES.flatMap((side) => [`players.${side}`, `players.${side}.username`, `players.${side}.bot.name`, `players.${side}.bot.step`, `players.${side}.bot`])];
export const BOT_QUEUED_READ_EVERY_MS = 3_000;
const ROUND_KINDS_THAT_CHANGE = ["player.joined", "round.starting", "round.started", "round.ended"];

function playerOf(line: RoundLine, side: Side): PlayerLine | undefined {
  return line.players.find((player) => player.side === side);
}

export function seatOfUser(line: RoundLine, username: string | undefined): Side | undefined {
  return seatsOfUser(line, username)[0];
}

export function seatsOfUser(line: RoundLine, username: string | undefined): Side[] {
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

export function openSeat(line: RoundLine): boolean {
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

interface RoundsProps {
  allocation: Allocation;
  closing: boolean;
  fresh: number | null;
  onChanged: () => void;
}

function Rounds({ allocation, closing, fresh, onChanged }: RoundsProps) {
  const username = useSession().me?.user;
  const join = useAction("post", "/api/rounds/{round_id}/players/{side}/join/");
  const start = useAction("post", "/api/rounds/{round_id}/start/");
  const end = useAction("post", "/api/rounds/{round_id}/end/");
  const joinPlayer = async (round: number, side: Side) => {
    if (await join.run({ params: { round_id: String(round), side } })) onChanged();
  };
  const [startingRound, setStartingRound] = useState<number | null>(null);
  const startRound = async (round: number) => {
    setStartingRound(round);
    notePressed(round);
    const started = await start.run({ params: { round_id: round } });
    if (!started) {
      setStartingRound(null);
      forgetPressed(round);
      return;
    }
    const line = allocation.rounds.find((one) => one.round === round);
    const mine = line ? seatOfUser(line, username) : undefined;
    if (mine) await readRoundAhead(round, true, mine);
    if (mine) navigate(to.player(round, mine), true);
    else onChanged();
  };
  const openSeats = allocation.rounds.filter((line) => line.phase !== "ended")
    .map((line) => `${line.round}:${seatOfUser(line, username) ?? ""}`).filter((seat) => !seat.endsWith(":")).join(",");
  useEffect(() => {
    for (const seat of openSeats.split(",").filter(Boolean)) {
      const [id, side] = seat.split(":");
      void readRoundAhead(Number(id), false, side === "attack" || side === "defence" ? side : undefined);
    }
  }, [openSeats]);
  const stillCreated = allocation.rounds.some((line) => line.round === startingRound && line.phase === "created");
  useEffect(() => {
    if (startingRound !== null && !start.busy && !stillCreated) setStartingRound(null);
  }, [startingRound, start.busy, stillCreated]);
  const startingShown = (line: RoundLine) => line.phase === "created" && startingRound === line.round;
  const endRound = async (round: number) => {
    if (await end.run({ params: { round_id: round } })) onChanged();
  };
  const [discarding, setDiscarding] = useState<number | null>(null);
  const [discardError, setDiscardError] = useState<ApiError | undefined>(undefined);
  const discard = async (round: number) => {
    setDiscarding(round);
    setDiscardError(undefined);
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
  const botQueued = allocation.rounds.some((line) => line.phase === "running" && line.players.some((player) => player.client === "bot" && player.bot_run === "queued"));
  useEffect(() => {
    if (!botQueued) return undefined;
    const every = setInterval(onChanged, BOT_QUEUED_READ_EVERY_MS);
    return () => clearInterval(every);
  }, [botQueued, onChanged]);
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
              {seatsFilled && <Button tone="primary" small busy={start.busy} disabled={closed || !allocation.ready} onClick={() => void startRound(line.round)}>{t("lobby.start")}</Button>}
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

interface PlayerChoice {
  kind: PlayerKind;
  username: string;
  bot: string;
  step: string;
  edited?: boolean;
}

function askOf(choice: PlayerChoice): PlayerAsk {
  if (choice.kind === "bot") return { bot: { step: choice.step } };
  if (choice.kind === "driven") return { bot: { name: choice.bot.trim() } };
  if (choice.username) return { username: choice.username };
  return { open: true };
}

function stepLabel(step: StepLine, side: Side) {
  const pace = step[side].pace;
  return (
    <span class="choice-lines">
      <span>{tFor("bot_step", step.id)}</span>
      <span>{tFor("lobby.step_pace", side, { minutes: Math.round(pace.window_s / 60), count: pace.per_window })}</span>
    </span>
  );
}

interface PlayerPickProps {
  side: Side;
  alone: boolean;
  botSide: boolean;
  openable: boolean;
  names: string[];
  me: string;
  staff: boolean;
  steps: StepLine[];
  choice: PlayerChoice;
  errors: Record<string, string>;
  onChoice: (choice: PlayerChoice) => void;
}

function seatOptions(names: string[], chosen: string, openable: boolean): Option[] {
  const listed = chosen && !names.includes(chosen) ? [...names, chosen] : names;
  return [...(openable ? [{ value: "", label: t("lobby.player_kind.open") }] : []), ...listed.map((name) => ({ value: name, label: name }))];
}

function PlayerPick({ side, alone, botSide, openable, names, me, staff, steps, choice, errors, onChoice }: PlayerPickProps) {
  const botKinds: Array<"bot" | "driven"> = staff ? ["bot", "driven"] : ["bot"];
  const stepError = errors[`players.${side}.bot.step`] ?? errors[`players.${side}.bot`] ?? errors[`players.${side}`];
  const seatError = errors[`players.${side}.username`] ?? errors[`players.${side}`];
  return (
    <Card pad="md">
      <Stack gap="sm">
        <Text strong tone="heading" small>{t(`col.${side}_player`)}</Text>
        {alone && <Text strong mono tone="heading">{me}</Text>}
        {botSide && botKinds.length > 1 && (
          <Choices inline name={`player-${side}`} value={choice.kind} onValue={(kind) => onChoice({ ...choice, kind: kind as PlayerKind })}
            options={botKinds.map((kind) => ({ value: kind, label: t(`lobby.player_kind.${kind}`) }))} />
        )}
        {!alone && !botSide && (
          <>
            <Select label={t(`col.${side}_player`)} value={choice.username} bad={Boolean(seatError)}
              options={seatOptions(names, choice.username, openable)}
              onValue={(username) => onChoice({ ...choice, kind: username ? "user" : "open", username, edited: true })} />
            {seatError && <Text tone="danger" small>{seatError}</Text>}
          </>
        )}
        {choice.kind === "bot" && (
          <Stack gap="sm">
            <Label>{t("lobby.step")}</Label>
            {steps.length > 0 && <Choices name={`step-${side}`} value={choice.step} onValue={(step) => onChoice({ ...choice, step })}
                options={steps.map((step) => ({ value: step.id, label: stepLabel(step, side) }))} />}
            {stepError && <Text tone="danger" small>{stepError}</Text>}
          </Stack>
        )}
        {choice.kind === "driven" && (
          <Field label={t("lobby.bot_name")} error={errors[`players.${side}.bot.name`] ?? errors[`players.${side}`]}>
            <Input mono spellcheck={false} value={choice.bot} onValue={(bot) => onChoice({ ...choice, bot })} />
          </Field>
        )}
      </Stack>
    </Card>
  );
}

interface CreateRoundProps {
  allocation: Allocation;
  asked: number | null;
  askedMatchup: Matchup | null;
  askedStep: string;
  askedPlayers: Record<Side, string>;
  problems: Problem[];
  steps: StepLine[];
  askedAgain: boolean;
  onCreated: (round: number) => void;
}

function matchupsOf(problems: Problem[]): Matchup[] {
  return MATCHUPS.filter((one) => playsTheWargame(one) || problems.some((problem) => problem.matchups.includes(one)));
}

export function matchupFor(problem: Problem | undefined): Matchup | null {
  if (!problem) return null;
  const learnerPlays: Matchup = problem.side === "attack" ? "atk_vs_bot" : "def_vs_bot";
  return problem.matchups.includes(learnerPlays) ? learnerPlays : ((problem.matchups[0] as Matchup | undefined) ?? null);
}

function stepsOf(problem: Problem | undefined, steps: StepLine[]): StepLine[] {
  return steps.filter((step) => problem?.bot_steps.includes(step.id));
}

type ProblemRead = ReturnType<typeof useProblemRead>;

function useProblemRead(problem: string) {
  return useResource("/api/problems/{problem_id}/", problem ? { params: { problem_id: Number(problem) } } : null);
}

function ProblemBody({ problem, read }: { problem: string; read: ProblemRead }) {
  if (!problem) return null;
  return (
    <Card pad="md">
      <Stack gap="sm">
        <Text strong tone="heading" small>{t("lobby.problem_body")}</Text>
        {read.data && String(read.data.id) === problem ? <ProblemText problem={read.data} /> : read.error ? <ErrorNotice error={read.error} /> : <Loading>{t("common.loading")}</Loading>}
      </Stack>
    </Card>
  );
}

function WargameAbout({ wargame }: { wargame: string }) {
  const about = wargameAbout(wargame);
  if (!about) return null;
  return (
    <Card pad="md">
      <Stack gap="sm">
        <Text strong tone="heading" small>{t("pane.brief_pvp")}</Text>
        <Text>{about}</Text>
      </Stack>
    </Card>
  );
}

function WargameObjectives({ objectives }: { objectives: AllocationObjective[] }) {
  if (!objectives.length) return null;
  return (
    <Card pad="md">
      <Stack gap="sm">
        <Text strong tone="heading" small>{t("lobby.objectives")}</Text>
        {objectives.map((objective) => <Text key={objective.key}>{objective.name}</Text>)}
      </Stack>
    </Card>
  );
}

function seatAsked(username: string, step: string): PlayerChoice {
  return { kind: username ? "user" : "open", username, bot: "", step };
}

function CreateRound({ allocation, asked, askedMatchup, askedStep, askedPlayers, problems, steps, askedAgain, onCreated }: CreateRoundProps) {
  const me = useSession().me;
  const staff = Boolean(me?.is_staff);
  const fitting = botRoundProblems(problems).filter((problem) => problem.wargame === allocation.wargame);
  const [problem, setProblem] = useState(asked ? String(asked) : "");
  const [chosenMatchup, setMatchup] = useState<Matchup | null>(null);
  const picked = chosenMatchup ?? askedMatchup ?? matchupFor(fitting.find((one) => one.id === asked)) ?? "pvp";
  const [players, setPlayers] = useState<Record<Side, PlayerChoice>>({
    attack: seatAsked(askedPlayers.attack, askedStep),
    defence: seatAsked(askedPlayers.defence, askedStep),
  });
  const [tokens, setTokens] = useState<Array<{ side: string; token: string; bot: string }>>([]);
  const [copied, setCopied] = useState("");
  const accounts = useResource("/api/accounts/", {});
  const names = (accounts.data ?? []).map((account) => account.username);
  const create = useAction("post", "/api/allocations/{allocation_id}/rounds/");
  const [made, setMade] = useState<number | null>(null);
  useEffect(() => setMade(null), [allocation]);
  const creating = create.busy || made !== null;
  const creatingFor = useSecondsWhile(creating);

  const allowed = matchupsOf(fitting);
  const matchup = allowed.includes(picked) ? picked : "pvp";
  const pvp = playsTheWargame(matchup);
  const alone = matchup === "sandbox";
  const forMatchup = pvp ? [] : fitting.filter((one) => one.matchups.includes(matchup));
  const chosen = pvp ? "" : (forMatchup.some((one) => String(one.id) === problem) ? problem : String(forMatchup[0]?.id ?? ""));
  const chosenProblem = forMatchup.find((one) => String(one.id) === chosen);
  const problemRead = useProblemRead(chosen);
  const formSettled = pvp || !chosen || problemRead.data !== undefined || problemRead.error !== undefined;
  const offered = stepsOf(chosenProblem, steps);
  const openable = (side: Side) => staff || pvp || PLAYERS_FOR[matchup][side] === "bot";
  const seatsCreatorOnly = (side: Side) => alone || !openable(side);
  const askedMine = SIDES.find((side) => me?.user && askedPlayers[side] === me.user);
  const creatorSide: Side | undefined = staff || !me?.user ? undefined
    : pvp ? (askedMine ?? (askedPlayers.attack && !askedPlayers.defence ? "defence" : "attack"))
      : SIDES.find((side) => PLAYERS_FOR[matchup][side] !== "bot");
  const seatOf = (side: Side): PlayerChoice => {
    const choice = players[side];
    if (seatsCreatorOnly(side)) return { ...choice, kind: "user", username: me?.user ?? "" };
    const step = offered.some((one) => one.id === choice.step) ? choice.step : (offered[0]?.id ?? "");
    if (PLAYERS_FOR[matchup][side] === "bot") return { ...choice, kind: choice.kind === "driven" && staff ? "driven" : "bot", step };
    const fallback = side === creatorSide ? (me?.user ?? "") : "";
    const username = choice.edited ? choice.username : (choice.username || fallback);
    return { ...choice, kind: username ? "user" : "open", step, username };
  };
  const unended = allocation.rounds.some((line) => line.phase !== "ended");
  const closed = allocation.closed !== null;
  const errors = fieldErrors(create.error);

  const pickMatchup = (next: Matchup) => {
    setMatchup(next);
    setSearch({ matchup: next });
    setPlayers((was) => ({
      attack: { ...was.attack, username: "", edited: false },
      defence: { ...was.defence, username: "", edited: false },
    }));
  };
  const pickProblem = (next: string) => {
    setProblem(next);
    setSearch({ problem: next || null });
  };
  const seats = { attack: seatOf("attack"), defence: seatOf("defence") };
  const pickSeat = (side: Side, choice: PlayerChoice) => {
    const other = SIDES.find((one) => one !== side) ?? side;
    const taken = choice.kind === "user" && PLAYERS_FOR[matchup][other] !== "bot" && seats[other].username === choice.username;
    setPlayers((was) => ({ ...was, [side]: choice, ...(taken ? { [other]: { ...was[other], username: "", edited: true } } : {}) }));
  };
  const stepless = SIDES.some((side) => seats[side].kind === "bot" && !seats[side].step);
  const fallen = allocation.objective_fallen;
  const blocked = closed || !allocation.ready || unended || fallen || (!pvp && !chosen) || stepless;

  const submit = async () => {
    if (blocked) return;
    const answered = await create.run({
      params: { allocation_id: allocation.allocation },
      body: { ...(pvp ? {} : { problem: Number(chosen) }), matchup, players: { attack: askOf(seats.attack), defence: askOf(seats.defence) } },
    });
    if (!answered) return;
    setMade(answered.round);
    setTokens(Object.entries(answered.bot_tokens).map(([side, token]) => ({
      side, token, bot: answered.players.find((player) => player.side === side)?.bot_name ?? "",
    })));
    onCreated(answered.round);
  };

  const copy = async (token: string) => {
    try {
      await navigator.clipboard.writeText(token);
      setCopied(token);
    } catch {
      setCopied("");
    }
  };

  const reason = fallen ? t("error.objective_fallen") : !allocation.ready ? t("lobby.not_ready") : !pvp && !forMatchup.length ? t("lobby.no_match_problem") : "";

  return (
    <Form onSubmit={() => void submit()}>
      <Task title={t("lobby.create")} side={(
        <InView when={askedAgain && formSettled}>
          <Row>
            {reason && <Text small>{reason}</Text>}
            <Button tone="primary" type="submit" busy={creating} disabled={blocked || creating}>{creating ? t("lobby.creating_elapsed", { seconds: creatingFor }) : t("lobby.create_submit")}</Button>
          </Row>
        </InView>
      )}>
        <Stack>
          {staff && tokens.map((one) => (
            <Notice key={one.side} tone="info" title={t("lobby.token_once")}
              detail={<Parts items={[tFor("side", one.side), one.bot ? <Text mono>{one.bot}</Text> : null].filter(Boolean)} />}>
              <Row>
                <Code>{one.token}</Code>
                <Button tone="ghost" small onClick={() => void copy(one.token)}>{copied === one.token ? t("lobby.copied") : t("lobby.copy")}</Button>
              </Row>
            </Notice>
          ))}
          <Stack gap="sm">
            <Label>{t("col.matchup")}</Label>
            <Choices name="matchup" value={matchup} onValue={(next) => pickMatchup(next as Matchup)}
              options={allowed.map((one) => ({ value: one, label: tFor("matchup", one) }))} />
            {errors.matchup && <Text tone="danger" small>{errors.matchup}</Text>}
          </Stack>
          {!pvp && (
            <Field label={t("col.problem")} error={errors.problem}>
              <Select value={chosen} onValue={pickProblem} disabled={!forMatchup.length}
                options={forMatchup.map((one) => ({ value: String(one.id), label: one.title }))} />
            </Field>
          )}
          {pvp && errors.problem && <Text tone="danger" small>{errors.problem}</Text>}
          <Columns shape="two">
            {SIDES.map((side) => (
              <PlayerPick key={side} side={side} alone={seatsCreatorOnly(side)} botSide={PLAYERS_FOR[matchup][side] === "bot"} openable={openable(side)} staff={staff} steps={offered}
                choice={seats[side]} errors={errors} names={names} me={me?.user ?? ""}
                onChoice={(choice) => pickSeat(side, choice)} />
            ))}
          </Columns>
          {pvp
            ? (
              <>
                <WargameAbout wargame={allocation.wargame} />
                <WargameObjectives objectives={allocation.objectives ?? []} />
                <MistakeRules />
              </>
            )
            : <ProblemBody problem={chosen} read={problemRead} />}
          <ErrorNotice error={create.error && { errors: create.error.errors.filter((error) => !INLINE_PATHS.includes(error.path)) }} />
        </Stack>
      </Task>
    </Form>
  );
}

const ASKED_AGAIN_KEYS = ["problem", "matchup", "step", "attack", "defence"];

export const EXPIRY_TICK_MS = 15_000;
const BUILD_FAILED = "range_build_failed";
export const RETURN_REREAD_MS = 3_000;

export function minutesUntil(at: string, now: number): number {
  return Math.max(0, Math.ceil((Date.parse(at) - now) / 60_000));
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
  const staff = Boolean(useSession().me?.is_staff);
  const [liveRound, setLiveRound] = useState<number | null>(null);
  const [fresh, setFresh] = useState<number | null>(null);
  const allocation = useResource("/api/allocations/{allocation_id}/", { params: { allocation_id: allocationId } }, {
    refreshOn: liveRound ? { round: liveRound, kinds: ROUND_KINDS_THAT_CHANGE } : undefined,
  });
  rememberAllocation(allocation.data);
  for (const line of allocation.data?.rounds ?? []) rememberRoundLine({ ...line, allocation: allocationId, operated: true });
  const problems = useResource("/api/problems/", {});
  const steps = useResource("/api/bot-steps/", {});
  const search = usePlace().search;
  const lastRound = latestRound(allocation.data?.rounds ?? []);
  const [remembered] = useState(() => rangeAskOf(allocationId));
  const [askedAgain] = useState(() => ASKED_AGAIN_KEYS.some((key) => search.get(key)));
  const asked = Number(search.get("problem")) || lastRound?.problem || remembered.problem || null;
  const askedMatchup = MATCHUPS.find((one) => one === (search.get("matchup") ?? lastRound?.matchup ?? remembered.matchup)) ?? null;
  const askKnown = allocation.data !== undefined;
  useEffect(() => {
    if (!askKnown || search.get("matchup") || !askedMatchup) return;
    setSearch({ matchup: askedMatchup, ...(asked && !search.get("problem") ? { problem: String(asked) } : {}) });
  }, [askKnown, askedMatchup, asked, search]);
  const draftAsked = staff && asked !== null && problems.data !== undefined && !problems.data.some((one) => one.id === asked);
  const draftRead = useResource("/api/problems/{problem_id}/", draftAsked && asked !== null ? { params: { problem_id: asked } } : null);
  const offeredProblems = !draftAsked ? problems.data : draftRead.data ? [...(problems.data ?? []), draftRead.data] : draftRead.error ? problems.data : undefined;
  const askedStep = search.get("step") ?? "";
  const askedPlayers = { attack: search.get("attack") ?? "", defence: search.get("defence") ?? "" };
  useEffect(() => rememberRangeAsk(allocationId, { problem: asked, matchup: askedMatchup ?? undefined }), [allocationId, asked, askedMatchup]);
  const close = useAction("post", "/api/allocations/{allocation_id}/close/");
  const shown = allocation.data;
  const live = shown?.rounds.find((line) => line.phase !== "ended")?.round ?? null;
  const closeWarning = closeWarningOf(shown?.rounds ?? []);

  const open = shown !== undefined && shown.closed === null;

  useEffect(() => setLiveRound(live), [live]);
  const liveBeforeStart = shown?.rounds.some((line) => line.round === live && (line.phase === "created" || line.phase === "starting")) === true;
  useEffect(() => (live !== null && liveBeforeStart ? followUntilStarted(live) : undefined), [live, liveBeforeStart]);
  useEffect(() => (open ? holdAllocation(allocationId) : undefined), [open, allocationId]);

  useEffect(() => {
    if (!shown || shown.ready || shown.closed !== null) return undefined;
    const abort = new AbortController();
    waitForAllocation(allocationId, { every: BUILD_WAIT_EVERY_MS, signal: abort.signal, onRead: allocation.setData }).catch(() => undefined);
    return () => abort.abort();
  }, [allocationId, shown?.ready, shown?.closed]);

  const [returning, setReturning] = useState(false);
  useEffect(() => {
    if (returning && shown?.closed) navigate(to.home(), true);
  }, [returning, shown?.closed]);
  const stillOpenAfterReturn = returning && !close.busy && shown?.closed === null && close.error?.has("timeout") === true;
  const rereadAllocation = allocation.reload;
  useEffect(() => {
    if (!stillOpenAfterReturn) return undefined;
    const timer = setInterval(rereadAllocation, RETURN_REREAD_MS);
    return () => clearInterval(timer);
  }, [stillOpenAfterReturn, rereadAllocation]);
  const giveBack = async () => {
    setReturning(true);
    if (await close.run({ params: { allocation_id: allocationId } })) navigate(to.home(), true);
    else allocation.reload();
  };
  const minutesLeft = useMinutesLeft(shown?.closed === null ? shown.expires_at : null);

  const name = t("allocation.name", { allocation: allocationId });
  const closing = close.busy && shown?.closed === null;
  const closingFor = useSecondsWhile(closing);
  const building = shown !== undefined && shown.closed === null && !shown.ready;
  const buildNow = useServerNow(building, ELAPSED_TICK_MS);
  const buildingFor = building ? Math.max(0, Math.floor((buildNow - Date.parse(shown.opened)) / 1000)) : 0;
  const state = building ? <Badge tone="warn">{t("lobby.preparing_elapsed", { elapsed: minutesSeconds(buildingFor) })}</Badge> : null;
  const buildFailed = shown?.closed_reason === BUILD_FAILED;
  const closedWord = shown && shown.closed !== null ? t("lobby.closed") : "";
  const host = useWargameHost(shown?.wargame);
  const facts = shown
    ? [
      ...(staff && shown.slot !== null ? [{ value: t("slot.name", { slot: shown.slot }), label: t("lobby.slot") }] : []),
      ...(minutesLeft !== null ? [{ value: t("lobby.expires_in", { minutes: minutesLeft }), label: t("lobby.expires") }] : []),
    ]
    : [];

  return (
    <AppPage title={name} crumbs={[{ label: name }]}>
      <Hero title={shown ? wargameName(shown.wargame) : name} badge={state}
        lead={host || closedWord ? [<Parts items={[host, closedWord].filter(Boolean)} />] : []}
        facts={facts}
        actions={shown && shown.closed === null
          ? <ConfirmButton busy={close.busy} confirm={t("lobby.close_confirm")} warning={closeWarning} onConfirm={() => void giveBack()}>{closing ? t("lobby.closing_elapsed", { seconds: closingFor }) : t("lobby.close")}</ConfirmButton>
          : undefined} />
      <PageBody>
        <Stack>
          <ErrorNotice error={allocation.error ?? close.error} />
          {buildFailed && <Notice tone="danger" title={t("lobby.build_failed")} />}
          {!shown && allocation.loading && <Loading>{t("common.loading")}</Loading>}
          {shown && (
            <>
              {shown.rounds.length > 0 && <Rounds allocation={shown} closing={closing} fresh={fresh} onChanged={allocation.reload} />}
              {shown.closed === null && !shown.rounds.some((line) => line.phase !== "ended") && offeredProblems && <CreateRound allocation={shown} asked={asked} askedMatchup={askedMatchup} askedStep={askedStep} askedPlayers={askedPlayers} problems={offeredProblems} steps={steps.data ?? []} askedAgain={askedAgain}
                onCreated={(round) => { setFresh(round); allocation.reload(); }} />}
            </>
          )}
        </Stack>
      </PageBody>
    </AppPage>
  );
}

function MistakeRules() {
  return <Text>{t("lobby.mistake_rule")}</Text>;
}
