import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { RoundLobby } from "./RoundLobby";
import { rangeAskKey } from "./rangeAsk";
import { t } from "../strings";
import { forgetServerClock } from "../api/serverClock";
import { forgetRounds } from "../roundMemory";
import { SessionContext } from "../api/hooks";
import { sendToRound } from "../testing/fakeEventSource";
import { ErrorNotice } from "../ui";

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

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

const notFound = () => json({ errors: [{ path: "", code: "not_found" }] }, 404);

const HUMAN_PLAYERS = [
  { side: "attack", client: "human", username: "red-player", bot_name: "", step: "", bot_run: null, left_of_round_s: null },
  { side: "defence", client: "human", username: "blue-player", bot_name: "", step: "", bot_run: null, left_of_round_s: null },
];

describe("range page reloaded with no query (round 1007)", () => {
  it("keeps the range's matchup from what the learner chose before and never falls back to 1:1", async () => {
    localStorage.setItem(rangeAskKey(968), JSON.stringify({ problem: 16, matchup: "def_vs_bot" }));
    history.replaceState(null, "", "/allocations/968");
    let problemsAnswer: (value: Response) => void = () => undefined;
    const problems = new Promise<Response>((resolve) => { problemsAnswer = resolve; });
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url.endsWith("/heartbeat/")) return json({ expires_at: "2026-01-01T00:30:00Z" });
      if (url === "/api/problems/") return problems;
      if (url.startsWith("/api/accounts/")) return json([]);
      if (url.startsWith("/api/bot-steps/")) return json([{ id: "2", attack: { pace: 1 }, defence: { pace: 1 } }]);
      if (url === "/api/allocations/968/") return json({ allocation: 968, wargame: "w1", slot: 1, ready: true, objective_fallen: false, expires_at: "2026-01-01T00:30:00Z", closed: null, ended_rounds: 0, rounds: [] });
      return notFound();
    }));
    render(<RoundLobby params={{ allocation: "968" }} />);
    await waitFor(() => expect(new URLSearchParams(location.search).get("matchup")).toBe("def_vs_bot"));
    expect(new URLSearchParams(location.search).get("problem")).toBe("16");
    expect(screen.queryByText(t("lobby.create_submit"))).toBeNull();
    problemsAnswer(json([{ id: 16, wargame: "w1", title: "Problem", side: "defence", matchups: ["def_vs_bot"], bot_steps: ["2"], published: true }]));
    await screen.findByText(t("lobby.create_submit"));
    expect(document.querySelector<HTMLInputElement>("input[name=matchup][value=def_vs_bot]")?.checked).toBe(true);
  });
});

describe("the bot level a learner picks in the lobby", () => {
  function levelServer(levels: string[]) {
    history.replaceState(null, "", "/allocations/968?problem=16&matchup=def_vs_bot");
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url.endsWith("/heartbeat/")) return json({ expires_at: "2026-01-01T00:30:00Z" });
      if (url === "/api/problems/") return json([{ id: 16, wargame: "w1", title: "Problem", side: "defence", matchups: ["def_vs_bot"], bot_steps: levels, published: true }]);
      if (url.startsWith("/api/accounts/")) return json([]);
      if (url.startsWith("/api/bot-steps/")) return json(["1", "2", "3"].map((id) => ({ id, attack: { pace: 1 }, defence: { pace: 1 } })));
      if (url === "/api/allocations/968/") return json({ allocation: 968, wargame: "w1", slot: 1, ready: true, objective_fallen: false, expires_at: "2026-01-01T00:30:00Z", closed: null, ended_rounds: 0, rounds: [] });
      return notFound();
    }));
    render(<RoundLobby params={{ allocation: "968" }} />);
  }

  const offered = () => [...document.querySelectorAll<HTMLInputElement>("input[name=step-attack]")].map((input) => input.value);

  it("offers all three levels of a problem that allows three", async () => {
    levelServer(["1", "2", "3"]);
    await screen.findByText(t("lobby.create_submit"));
    await waitFor(() => expect(offered()).toEqual(["1", "2", "3"]));
  });

  it("offers the one level of a problem that allows one", async () => {
    levelServer(["2"]);
    await screen.findByText(t("lobby.create_submit"));
    await waitFor(() => expect(offered()).toEqual(["2"]));
  });
});

describe("a range with an empty seat", () => {
  it("shows no start button while a seat is empty", async () => {
    const lineWith = (players: unknown[]) => ({ round: 3706, wargame: "w1", problem: null, problem_title: null, matchup: "pvp", phase: "created", ending: false, players });
    let players: unknown[] = [HUMAN_PLAYERS[0], { ...HUMAN_PLAYERS[1], username: null }];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url.endsWith("/heartbeat/")) return json({ expires_at: LATER });
      if (url === "/api/problems/" || url.startsWith("/api/bot-steps/") || url.startsWith("/api/accounts/")) return json([]);
      if (url === "/api/allocations/961/") return json({ allocation: 961, wargame: "w1", slot: 1, ready: true, objective_fallen: false, expires_at: LATER, closed: null, ended_rounds: 0, objectives: [], rounds: [lineWith(players)] });
      return notFound();
    }));
    history.replaceState(null, "", "/allocations/961");
    const shown = render(<RoundLobby params={{ allocation: "961" }} />);
    await waitFor(() => expect(document.body.textContent).toContain(t("lobby.discard")));
    expect(screen.queryByRole("button", { name: t("lobby.start") })).toBeNull();
    cleanup();
    shown.unmount();
    players = HUMAN_PLAYERS;
    render(<RoundLobby params={{ allocation: "961" }} />);
    await screen.findByRole("button", { name: t("lobby.start") });
  });

  const LATER = new Date(Date.now() + 3_600_000).toISOString();

  const seat = (side: string, username: string | null) => ({ side, client: "human", username, bot_name: "", step: "", bot_run: null, left_of_round_s: null });

  const lineWith = (players: unknown[]) => ({ round: 3801, wargame: "w1", problem: null, problem_title: null, matchup: "pvp", phase: "created", ending: false, players });

  const session = { me: { user: "red-player", approved: true, is_staff: false, must_change_password: false }, loading: false, reload: () => undefined, signedIn: () => undefined };

  const lobby = (players: unknown[]) => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url.endsWith("/heartbeat/")) return json({ expires_at: LATER });
      if (url === "/api/problems/" || url.startsWith("/api/bot-steps/") || url.startsWith("/api/accounts/")) return json([]);
      if (url === "/api/allocations/971/") return json({ allocation: 971, wargame: "w1", slot: 1, ready: true, objective_fallen: false, expires_at: LATER, closed: null, ended_rounds: 0, objectives: [], rounds: [lineWith(players)] });
      return json({ errors: [{ path: "", code: "not_found" }] }, 404);
    }));
    history.replaceState(null, "", "/allocations/971");
    return render(<SessionContext.Provider value={session}><RoundLobby params={{ allocation: "971" }} /></SessionContext.Provider>);
  };

  it("names the seat the round waits for in its state, and offers no console yet", async () => {
    lobby([seat("attack", "red-player"), seat("defence", null)]);
    expect(await screen.findByText(t("lobby.awaiting_seat", { seat: t("col.defence_player") }))).toBeTruthy();
    expect(screen.queryByText(t("page.attack"))).toBeNull();
    expect(screen.queryByRole("button", { name: t("lobby.start") })).toBeNull();
  });

  it("offers the console beside the start once both seats are filled", async () => {
    lobby([seat("attack", "red-player"), seat("defence", "blue-player")]);
    await screen.findByRole("button", { name: t("lobby.start") });
    await waitFor(() => expect(screen.getByText(t("page.attack")).closest("a")?.getAttribute("href")).toContain("3801"));
    expect(screen.getByText(t("phase.created"))).toBeTruthy();
  });
});

describe("a staff member playing an unpublished problem", () => {
  it("offers the asked draft problem, read on its own since the learner list leaves it out", async () => {
    const me = { user: "admin", approved: true, is_staff: true, must_change_password: false, opens: ["pvp", "def_vs_bot", "atk_vs_bot"] };
    history.replaceState(null, "", "/allocations/970?problem=31");
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url.endsWith("/heartbeat/")) return json({ expires_at: "2099-01-01T00:30:00Z" });
      if (url === "/api/problems/") return json([]);
      if (url === "/api/problems/31/") return json({ id: 31, wargame: "w1", title: "Draft round", summary: "", body: "Draft body", side: "defence", matchups: ["def_vs_bot"], bot_steps: ["2"] });
      if (url.startsWith("/api/accounts/")) return json([]);
      if (url.startsWith("/api/bot-steps/")) return json([{ id: "2", attack: { pace: 1 }, defence: { pace: 1 } }]);
      if (url === "/api/allocations/970/") return json({ allocation: 970, wargame: "w1", slot: 1, ready: true, objective_fallen: false, expires_at: "2099-01-01T00:30:00Z", closed: null, ended_rounds: 0, objectives: [], rounds: [] });
      return notFound();
    }));
    render(
      <SessionContext.Provider value={{ me, loading: false, reload: () => undefined, signedIn: () => undefined }}>
        <RoundLobby params={{ allocation: "970" }} />
      </SessionContext.Provider>,
    );
    await screen.findByText(t("lobby.create_submit"));
    await waitFor(() => expect(document.body.textContent).toContain("Draft body"));
    expect(document.querySelector<HTMLInputElement>("input[name=matchup][value=def_vs_bot]")?.checked).toBe(true);
  });
});

describe("a start the server refuses", () => {
  const REFUSED = [
    { path: "text", code: "suricata_syntax", params: { message: "E: detect-parse: Signature missing required value \"sid\".", sensor: "cr-ids" } },
    { path: "text", code: "suricata_syntax", line: 11, params: { message: "E: detect: error parsing signature \"alert http any any -> any any (msg:\"x\";\" from file local.rules at line 11", sensor: "cr-ids" } },
    { path: "text", code: "suricata_syntax", params: { message: "E: suricata: Loading signatures failed.", sensor: "cr-ids" } },
  ];

  it("puts the round's line back to 시작 and 삭제 at once, and the refusal goes with the round it was about", async () => {
    const expires = new Date(Date.now() + 3_600_000).toISOString();
    const line = (round: number, phase: string) => ({ round, wargame: "w1", problem: null, problem_title: null, matchup: "pvp", phase, ending: false, players: HUMAN_PLAYERS,
      starting_since: phase === "starting" ? new Date(Date.now() - 5_000).toISOString() : null });
    let rounds = [line(3900, "ended"), line(3901, "created")];
    let refuse: () => void = () => undefined;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url.endsWith("/heartbeat/")) return json({ expires_at: expires });
      if (url === "/api/rounds/3901/start/") {
        rounds = [line(3900, "ended"), line(3901, "starting")];
        await new Promise<void>((done) => { refuse = done; });
        rounds = [line(3900, "ended"), line(3901, "created")];
        return json({ errors: REFUSED }, 422);
      }
      if (url === "/api/rounds/3901/discard/") {
        rounds = [line(3900, "ended")];
        return new Response(null, { status: 204 });
      }
      if (url === "/api/problems/" || url.startsWith("/api/bot-steps/") || url.startsWith("/api/accounts/")) return json([]);
      if (url === "/api/allocations/972/") return json({ allocation: 972, wargame: "w1", slot: 1, ready: true, objective_fallen: false, expires_at: expires, closed: null, ended_rounds: 1, objectives: [], rounds });
      return notFound();
    }));
    history.replaceState(null, "", "/allocations/972");
    render(<RoundLobby params={{ allocation: "972" }} />);
    fireEvent.click(await screen.findByRole("button", { name: t("lobby.start") }));
    sendToRound(3901, { id: 1, kind: "round.starting" });
    await screen.findByRole("button", { name: t("lobby.end") });
    refuse();
    await screen.findByRole("button", { name: t("lobby.start") });
    expect(screen.getByText(t("phase.created"))).toBeTruthy();
    expect(document.body.textContent).not.toMatch(/시작하는 중/);
    expect(document.body.textContent).toContain(t("error.suricata_syntax"));
    fireEvent.click(screen.getByRole("button", { name: t("lobby.discard") }));
    fireEvent.click(screen.getByRole("button", { name: t("lobby.discard_confirm") }));
    await waitFor(() => expect(document.body.textContent).not.toContain("3901"));
    expect(document.body.textContent).not.toContain(t("error.suricata_syntax"));
  });

  it("says once what a tool refused, with the line, and gives the tool's own words as code", () => {
    render(<ErrorNotice error={{ errors: REFUSED }} />);
    const told = screen.getByRole("alert");
    expect(told.querySelector("code")!.textContent).toBe(REFUSED.map((one) => one.params.message).join("\n"));
    expect(told.textContent!.replace(told.querySelector("code")!.textContent!, "")).toBe(t("error.at_line", { line: 11, message: t("error.suricata_syntax") }));
  });
});
