import { useState } from "preact/hooks";
import type { Schemas } from "../api/client";
import { useAction, useResource, useSession } from "../api/hooks";
import { useSecondsWhile } from "../elapsed";
import { MATCHUPS, type Matchup } from "../matchups";
import { fieldErrors, t, tFor } from "../strings";
import {
  Button, Card, Choices, Code, Columns, CopyButton, ErrorNotice, Field, Form, Input, Label, Notice, Parts, Row, Select, Stack, Text, type Option,
} from "../ui";
import { playsTheWargame } from "./roundText";

type Allocation = Schemas["AllocationDetail"];
type PlayerAsk = Schemas["PlayerAskRequest"];
type Problem = Schemas["LearnerProblemSummary"];
type Side = Schemas["PlayerSideEnum"];
type StepLine = Schemas["StepLine"];

export const SIDES: Side[] = ["attack", "defence"];

const BOT_SIDE: Partial<Record<Matchup, Side>> = { def_vs_bot: "attack", atk_vs_bot: "defence" };
const INLINE_PATHS = ["problem", "matchup", ...SIDES.flatMap((side) => [`players.${side}`, `players.${side}.username`, `players.${side}.bot.name`, `players.${side}.bot.step`, `players.${side}.bot`])];

export interface BotToken {
  side: string;
  token: string;
  bot: string;
}

export interface MadeRound {
  round: number;
  tokens: BotToken[];
  matchup: Matchup;
  problem: number | null;
}

export function BotTokens({ tokens }: { tokens: BotToken[] }) {
  return (
    <>
      {tokens.map((one) => (
        <Notice key={one.side} tone="info" title={t("lobby.token_once")}
          detail={<Parts items={[tFor("side", one.side), one.bot ? <Text mono>{one.bot}</Text> : null].filter(Boolean)} />}>
          <Row>
            <Code>{one.token}</Code>
            <CopyButton text={one.token} />
          </Row>
        </Notice>
      ))}
    </>
  );
}

export function stepsOf(problem: Problem | undefined, steps: StepLine[]): StepLine[] {
  return steps.filter((step) => problem?.bot_steps.includes(step.id));
}

export function stepLabel(step: StepLine, side: Side, shape = "choice-lines") {
  const pace = step[side].pace;
  return (
    <span class={shape}>
      <span>{tFor("bot_step", step.id)}</span>
      <span>{tFor("lobby.step_pace", side, { minutes: Math.round(pace.window_s / 60), count: pace.per_window })}</span>
    </span>
  );
}

interface SeatChoice {
  driven: boolean;
  username: string;
  bot: string;
  step: string;
}

function askOf(choice: SeatChoice, botSide: boolean): PlayerAsk {
  if (botSide) return { bot: choice.driven ? { name: choice.bot.trim() } : { step: choice.step } };
  return choice.username ? { username: choice.username } : { open: true };
}

function seatOptions(names: string[], chosen: string): Option[] {
  const listed = chosen && !names.includes(chosen) ? [...names, chosen] : names;
  return [{ value: "", label: t("lobby.player_kind.open") }, ...listed.map((name) => ({ value: name, label: name }))];
}

interface SeatPickProps {
  side: Side;
  botSide: boolean;
  names: string[];
  steps: StepLine[];
  choice: SeatChoice;
  errors: Record<string, string>;
  onChoice: (choice: SeatChoice) => void;
}

function SeatPick({ side, botSide, names, steps, choice, errors, onChoice }: SeatPickProps) {
  const path = `players.${side}`;
  if (!botSide) {
    return (
      <Field label={t(`col.${side}_player`)} error={errors[`${path}.username`] ?? errors[path]}>
        <Select value={choice.username} options={seatOptions(names, choice.username)} onValue={(username) => onChoice({ ...choice, username })} />
      </Field>
    );
  }
  const stepError = errors[`${path}.bot.step`] ?? errors[`${path}.bot`] ?? errors[path];
  return (
    <Stack gap="sm">
      <Label>{t(`col.${side}_player`)}</Label>
      <Choices inline name={`kind-${side}`} value={choice.driven ? "driven" : "bot"} onValue={(kind) => onChoice({ ...choice, driven: kind === "driven" })}
        options={["bot", "driven"].map((kind) => ({ value: kind, label: tFor("lobby.player_kind", kind) }))} />
      {choice.driven
        ? (
          <Field label={t("lobby.bot_name")} error={errors[`${path}.bot.name`] ?? errors[path]}>
            <Input mono spellcheck={false} value={choice.bot} onValue={(bot) => onChoice({ ...choice, bot })} />
          </Field>
        )
        : (
          <>
            {steps.length > 0 && <Choices name={`step-${side}`} value={choice.step} onValue={(step) => onChoice({ ...choice, step })}
              options={steps.map((step) => ({ value: step.id, label: stepLabel(step, side) }))} />}
            {stepError && <Text tone="danger" small>{stepError}</Text>}
          </>
        )}
    </Stack>
  );
}

export interface RoundByHandProps {
  allocation: Allocation;
  matchup: Matchup;
  problem: number | null;
  players: Record<Side, string>;
  problems: Problem[];
  steps: StepLine[];
  onMade: (made: MadeRound) => void;
}

export function RoundByHand({ allocation, matchup: askedMatchup, problem: askedProblem, players: askedPlayers, problems, steps, onMade }: RoundByHandProps) {
  const me = useSession().me?.user ?? "";
  const [matchup, setMatchup] = useState(askedMatchup);
  const [problem, setProblem] = useState(askedProblem);
  const [seats, setSeats] = useState<Record<Side, SeatChoice>>({
    attack: { driven: false, username: askedPlayers.attack, bot: "", step: "" },
    defence: { driven: false, username: askedPlayers.defence, bot: "", step: "" },
  });
  const accounts = useResource("/api/accounts/", {});
  const create = useAction("post", "/api/allocations/{allocation_id}/rounds/");
  const creatingFor = useSecondsWhile(create.busy);
  const errors = fieldErrors(create.error);

  const names = (accounts.data ?? []).map((account) => account.username);
  const fitting = problems.filter((one) => one.matchups.includes(matchup));
  const chosen = playsTheWargame(matchup) ? undefined : fitting.find((one) => one.id === problem) ?? fitting[0];
  const offered = stepsOf(chosen, steps);
  const botSide = BOT_SIDE[matchup];
  const alone = matchup === "sandbox";
  const seatOf = (side: Side): SeatChoice => ({
    ...seats[side],
    username: alone ? me : seats[side].username,
    step: offered.some((one) => one.id === seats[side].step) ? seats[side].step : (offered[0]?.id ?? ""),
  });
  const pickSeat = (side: Side, choice: SeatChoice) => setSeats((was) => {
    const other = side === "attack" ? "defence" : "attack";
    const taken = choice.username !== "" && was[other].username === choice.username;
    return { ...was, [side]: choice, ...(taken ? { [other]: { ...was[other], username: "" } } : {}) };
  });
  const stepless = botSide !== undefined && !seats[botSide].driven && !seatOf(botSide).step;
  const blocked = !allocation.ready || allocation.objective_fallen || stepless;

  const submit = async () => {
    if (blocked) return;
    const answered = await create.run({
      params: { allocation_id: allocation.allocation },
      body: {
        ...(chosen ? { problem: chosen.id } : {}), matchup,
        players: { attack: askOf(seatOf("attack"), botSide === "attack"), defence: askOf(seatOf("defence"), botSide === "defence") },
      },
    });
    if (!answered) return;
    onMade({
      round: answered.round, matchup, problem: chosen?.id ?? null,
      tokens: Object.entries(answered.bot_tokens).map(([side, token]) => ({
        side, token, bot: answered.players.find((player) => player.side === side)?.bot_name ?? "",
      })),
    });
  };

  return (
    <Card>
      <details class="fold" open={SIDES.some((side) => askedPlayers[side]) && !SIDES.some((side) => askedPlayers[side] === me)}>
        <summary>{t("lobby.by_hand")}</summary>
        <Form onSubmit={() => void submit()}>
          <Stack gap="sm">
            <Label>{t("col.matchup")}</Label>
            <Choices name="matchup" value={matchup} onValue={(next) => setMatchup(next as Matchup)}
              options={MATCHUPS.filter((one) => playsTheWargame(one) || problems.some((held) => held.matchups.includes(one))).map((one) => ({ value: one, label: tFor("matchup", one) }))} />
            {errors.matchup && <Text tone="danger" small>{errors.matchup}</Text>}
          </Stack>
          {chosen && (
            <Field label={t("col.problem")} error={errors.problem}>
              <Select value={String(chosen.id)} onValue={(next) => setProblem(Number(next))} options={fitting.map((one) => ({ value: String(one.id), label: one.title }))} />
            </Field>
          )}
          {!alone && (
            <Columns shape="two">
              {SIDES.map((side) => (
                <SeatPick key={side} side={side} botSide={botSide === side} names={names} steps={offered} choice={seatOf(side)} errors={errors}
                  onChoice={(choice) => pickSeat(side, choice)} />
              ))}
            </Columns>
          )}
          <ErrorNotice error={create.error && { errors: create.error.errors.filter((error) => !INLINE_PATHS.includes(error.path)) }} />
          <Row>
            <Button type="submit" busy={create.busy} disabled={blocked}>{create.busy ? t("lobby.creating_elapsed", { seconds: creatingFor }) : t("lobby.create_submit")}</Button>
          </Row>
        </Form>
      </details>
    </Card>
  );
}
