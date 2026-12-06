import { act, cleanup, render, waitFor } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { FOLLOW_AT_MOST_EVERY_MS, followNow } from "../api/follow";
import { forgetServerClock } from "../api/serverClock";
import { RoundAttack } from "../pages/RoundAttack";
import { RoundDefence } from "../pages/RoundDefence";
import { forgetRounds, rememberAllocation, rememberLootTaken, rememberObjectives, rememberRound, rememberRoundLine } from "../roundMemory";
import { t } from "../strings";

type Step = "waiting" | "running" | "last_minute" | "ending" | "ended_pending" | "judged";
type Seat = "opener" | "joiner";

const STEPS: Step[] = ["waiting", "running", "last_minute", "ending", "ended_pending", "judged"];
const SEATS: Seat[] = ["opener", "joiner"];
const PAGES = [["red", RoundAttack], ["blue", RoundDefence]] as const;

const STEP_EVENTS: Record<Step, string[]> = {
  waiting: [],
  running: ["round.started", "rule.applied", "player.joined"],
  last_minute: ["objective.lost", "player.joined"],
  ending: ["player.joined", "objective.lost"],
  ended_pending: ["round.ended"],
  judged: ["round.judged"],
};

const PLAYERS = [
  { side: "attack", client: "human", username: "red-player", bot_name: "", step: "", bot_run: null, left_of_round_s: null },
  { side: "defence", client: "human", username: "blue-player", bot_name: "", step: "", bot_run: null, left_of_round_s: null },
];

const OBJECTIVES = [{ key: "a", name: "Objective A" }, { key: "b", name: "Objective B" }];

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

const notFound = () => json({ errors: [{ path: "", code: "not_found" }] }, 404);
const running409 = () => json({ errors: [{ path: "", code: "round_running" }] }, 409);

function phaseOf(step: Step): string {
  if (step === "waiting") return "created";
  return step === "ended_pending" || step === "judged" ? "ended" : "running";
}

function endsAtOf(step: Step): string | null {
  if (step === "waiting") return null;
  if (step === "last_minute") return new Date(Date.now() + 30_000).toISOString();
  return new Date(Date.now() + 600_000).toISOString();
}

function roundOf(round: number, step: Step, seat: Seat) {
  const over = step === "ended_pending" || step === "judged";
  return {
    round, allocation: 970, wargame: "board", problem: null, matchup: "pvp", phase: phaseOf(step), ending: step === "ending", players: PLAYERS,
    started: step === "waiting" ? null : "2026-01-01T00:00:00Z", ends_at: endsAtOf(step), ended: over ? "2026-01-01T00:10:00Z" : null,
    end_reason: over ? "time_limit" : "", ended_by: "", ended_by_role: "", operated: seat === "opener", judge_at: over ? new Date(Date.now() + 600_000).toISOString() : null,
  };
}

function objectivesOf(step: Step) {
  const fallen = STEPS.indexOf(step) >= STEPS.indexOf("last_minute");
  return [
    { key: "a", name: "Objective A", state: fallen ? "lost" : "kept", seen: fallen ? true : null, penalty: false },
    { key: "b", name: "Objective B", state: "kept", seen: null, penalty: false },
  ];
}

function stateOf(round: number, step: Step) {
  const started = step !== "waiting";
  return {
    round, matchup: "pvp", phase: phaseOf(step), started: null, ends_at: endsAtOf(step), end_reason: "",
    brief: { title: "Board", summary: "", body: "" }, target: { public_url: "http://board.fsl.aps.or.kr/", hosts: ["board.fsl.aps.or.kr"] },
    objectives: objectivesOf(step),
    origins: [], remaining: started ? { origin: { id: "ar-1", label: "AR", ip: "181.8.0.10" }, left: 4, total: 5, spent: [] } : { origin: null, left: 0, total: 0, spent: [] },
    takes_loot: true, ids: { version: started ? 1 : 0 }, waf: { version: started ? 1 : 0 }, alerts_total: 0,
    mistakes: { counted: true, allowed: 3, left: 3, made: [] },
  };
}

function scoreOf(step: Step) {
  const judged = step === "judged";
  return {
    pending: !judged,
    objectives: {
      lost: [{ key: "a", name: "Objective A", detected: true, responded: true, penalty: false, response_seconds: 42, difficulty: 1 }],
      kept: [{ key: "b", name: "Objective B" }],
    },
    free_actions: { by_origin: [] },
    mistakes: [],
  };
}

function versionsOf(step: Step) {
  return step === "waiting" ? [] : [{ version: 1, applied_at: "2026-01-01T00:00:00Z", tested: null, same_as_tested: true, sha: "a", source: "setup" }];
}

interface Range {
  step: Step;
  queued: Array<{ id: number; kind: string; at: string; player_side: null; body: Record<string, unknown> }>;
  next: number;
}

function serve(round: number, seat: Seat, range: Range, gate: Promise<void>) {
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    await gate;
    const url = String(input);
    const step = range.step;
    if (url.includes("/events/")) {
      const events = range.queued.splice(0);
      return json({ events, next: range.next, judged: false });
    }
    if (url === `/api/rounds/${round}/`) return json(roundOf(round, step, seat));
    if (url.includes("/state/")) return json(stateOf(round, step));
    if (url.includes("/score/")) return phaseOf(step) === "ended" || step === "ending" ? json(scoreOf(step)) : running409();
    if (url.includes("/versions/")) return json(versionsOf(step));
    return notFound();
  }));
}

function primeAsTheAppDoes(round: number, seat: Seat): void {
  rememberLootTaken("board", true);
  if (seat === "opener") {
    rememberAllocation({ allocation: 970, wargame: "board", slot: 1, ready: true, objective_fallen: false, expires_at: "2026-01-01T01:00:00Z", closed: null, ended_rounds: 0, rounds: [], objectives: OBJECTIVES } as never);
    rememberRoundLine({ round, phase: "created", matchup: "pvp", wargame: "board", ending: false, players: PLAYERS as never, allocation: 970, operated: true });
    return;
  }
  rememberRoundLine({ round, phase: "created", matchup: "pvp", wargame: "board", ending: false, players: PLAYERS as never });
  rememberRound(roundOf(round, "waiting", seat) as never);
  rememberObjectives("board", OBJECTIVES);
}

const MODIFIERS = /^(badge-|notice-|tone-|btn-|is-lost$|is-reserved$|data-)/;
const ONE_LINE = ["row-line", "badges", "objective-head"];

function shapeOf(element: Element): string {
  const name = [element.tagName.toLowerCase(), ...[...element.classList].filter((one) => !MODIFIERS.test(one)).sort()].join(".");
  if (element.hasAttribute("hidden")) return `${name}(folded)`;
  if (element.tagName === "DD" || ONE_LINE.some((one) => element.classList.contains(one))) return `${name}(one line)`;
  const children = [...element.children];
  if (!children.length) return `${name}${(element.textContent ?? "").length ? "·" : "∅"}`;
  return `${name}[${children.map(shapeOf).join(",")}]`;
}

interface Slots {
  header: string[];
  cards: Array<[string, string]>;
  rail: string[];
}

function slotsNow(): Slots {
  const main = document.querySelector("main.app-main");
  const header = [...(main?.children ?? [])].filter((child) => !child.classList.contains("console")).map(shapeOfHeader);
  const cards = [...document.querySelectorAll<HTMLElement>(".dock-card")].filter((card) => !card.hidden)
    .map((card): [string, string] => [card.querySelector(".dock-handle h2")?.textContent ?? "", shapeOf(card.querySelector(".dock-body")!)]);
  const rail = [...document.querySelectorAll(".rail-btn")].map((button) => button.textContent ?? "");
  return { header, cards, rail };
}

function shapeOfHeader(element: Element): string {
  return [element.tagName.toLowerCase(), ...element.classList].join(".");
}

async function settle(): Promise<void> {
  for (let turn = 0; turn < 30; turn += 1) await Promise.resolve();
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
  forgetRounds();
  forgetServerClock();
  try {
    localStorage.clear();
  } catch {
    return;
  }
  history.replaceState(null, "", "/");
});

describe("every console slot keeps its height from the first paint to the judged result", () => {
  const cases = SEATS.flatMap((seat) => PAGES.map(([team, Page]) => [team, seat, Page] as const));

  it.each(cases)("%s console, %s", async (_team, seat, Page) => {
    const round = 3800 + SEATS.indexOf(seat) * 2 + (Page === RoundAttack ? 0 : 1);
    vi.useFakeTimers({ toFake: ["Date"] });
    primeAsTheAppDoes(round, seat);
    const range: Range = { step: "waiting", queued: [], next: 0 };
    let open!: () => void;
    serve(round, seat, range, new Promise<void>((done) => { open = done; }));
    render(<Page params={{ round: String(round) }} />);
    const first = slotsNow();
    expect(first.cards.map(([title]) => title)).toContain(t("pane.objectives"));
    await act(async () => {
      open();
      await settle();
    });
    const opponent = Page === RoundAttack ? "blue-player" : "red-player";
    await waitFor(() => expect(document.querySelector(".roundbar")?.textContent).toContain(opponent));
    for (const step of STEPS) {
      range.step = step;
      for (const kind of STEP_EVENTS[step]) {
        range.next += 1;
        range.queued.push({ id: range.next, kind, at: new Date().toISOString(), player_side: null, body: {} });
      }
      vi.setSystemTime(Date.now() + FOLLOW_AT_MOST_EVERY_MS);
      await act(async () => {
        followNow(round);
        await settle();
      });
      await act(async () => {
        await new Promise((done) => setTimeout(done, 30));
        await settle();
      });
      const now = slotsNow();
      expect({ step, ...now }).toEqual({ step, ...first });
    }
    expect(document.querySelector(".objective-marks")?.textContent).toContain(t("objective.detected", { mark: t("mark.yes") }));
    expect(document.querySelector(".objective-marks .badge:not(.is-reserved)")).toBeNull();
  });
});
