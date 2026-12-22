import { ApiError } from "../api/client";
import { cleanup, fireEvent, render, screen } from "@testing-library/preact";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { HEARTBEAT_EVERY_MS } from "../api/follow";
import { allocationStream, FakeEventSource, sayOn, sendToRound } from "../testing/fakeEventSource";
import { SessionContext } from "../api/hooks";
import { t, tFor } from "../strings";
import { Access } from "./Access";
import { byEndDescending, playerOf, RecordPage, RECORDS_PER_PAGE, Records } from "./Records";
import { botRoundProblems, endReasonText, endedByText } from "./roundText";
import { noNewObjective } from "../panes/Loot";
import { Signup } from "./Signup";
import { readFileSync } from "node:fs";
import { score } from "../../mock/fixtures/result";
import { Login, safeNext } from "./Login";
import { Result, viewerSide } from "./Result";
import { RoundAttack } from "./RoundAttack";
import { RoundDefence } from "./RoundDefence";
import { RoundHeader } from "../console/RoundHeader";
import { forgetServerClock } from "../api/serverClock";
import { openSeat, RoundLobby } from "./RoundLobby";
import { heldRangeLine, heldRangeOf, Home, HOME_PAST_RECORDS, latestFirst, mySides, ProblemTiles } from "./Home";
import { rememberWargames, wargameName } from "../wargame";
import { isPaneId } from "../panes/registry";
import { Table, TopNav } from "../ui";


function json(body: unknown): Response {
  return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
}

function allocationAnswering(allocation: number, closed: string | null) {
  const beats: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url.endsWith("/heartbeat/") && init?.method === "POST") {
      beats.push(url);
      return json({ expires_at: "2026-01-01T00:30:00Z" });
    }
    if (url.startsWith("/api/problems/") || url.startsWith("/api/bot-steps/") || url.startsWith("/api/accounts/")) return json([]);
    return json({ allocation, wargame: "w1", slot: 1, ready: true, expires_at: "2026-01-01T00:30:00Z", closed, rounds: [] });
  }));
  return beats;
}

async function settle(): Promise<void> {
  for (let turn = 0; turn < 5; turn += 1) await Promise.resolve();
}

beforeEach(() => {
  document.cookie = "cr_csrf=token";
  vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("RoundLobby", () => {
  it("holds an open allocation from load until it leaves the page", async () => {
    const beats = allocationAnswering(61, null);
    const page = render(<RoundLobby params={{ allocation: "61" }} />);
    await vi.waitFor(() => expect(beats).toEqual(["/api/allocations/61/heartbeat/"]));
    vi.advanceTimersByTime(HEARTBEAT_EVERY_MS);
    await vi.waitFor(() => expect(beats.length).toBe(2));
    page.unmount();
    vi.advanceTimersByTime(HEARTBEAT_EVERY_MS * 3);
    await settle();
    expect(beats.length).toBe(2);
  });

  it("never beats for a closed allocation", async () => {
    const beats = allocationAnswering(62, "2026-01-01T00:10:00Z");
    const page = render(<RoundLobby params={{ allocation: "62" }} />);
    await vi.waitFor(() => expect(page.container.textContent).toContain("62"));
    vi.advanceTimersByTime(HEARTBEAT_EVERY_MS * 3);
    await settle();
    expect(beats).toEqual([]);
  });
});

describe("RoundHeader holding the range", () => {
  function roundAnswering(phase: string) {
    const beats: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/heartbeat/") && init?.method === "POST") {
        beats.push(url);
        return json({ expires_at: "2026-01-01T00:30:00Z" });
      }
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url.endsWith("/state/")) return json({ phase, objectives: [], origins: [] });
      return json({ round: 84, wargame: "w1", allocation: 65, operated: true, matchup: "pvp", phase, players: [], ends_at: null, started: null, ending: false, end_reason: phase === "ended" ? "time_limit" : "" });
    }));
    return beats;
  }

  it("holds the range while the round has not ended", async () => {
    const beats = roundAnswering("running");
    render(<RoundHeader round={84} side="defence" />);
    await vi.waitFor(() => expect(beats).toEqual(["/api/allocations/65/heartbeat/"]));
  });

  it("sends no heartbeat from an ended round's console, so a returned range answers no 409", async () => {
    const beats = roundAnswering("ended");
    const page = render(<RoundHeader round={84} side="defence" />);
    await vi.waitFor(() => expect(page.container.textContent).toContain(t("round.see_result")));
    vi.advanceTimersByTime(HEARTBEAT_EVERY_MS * 2);
    await settle();
    expect(beats).toEqual([]);
  });
});

describe("RoundLobby rounds", () => {
  const learner = { user: "learner-one", approved: true, is_staff: false, must_change_password: false };

  function human(side: string, username: string | null) {
    return { side, client: "human", username, bot_name: "", step: "", bot_run: null };
  }

  function lobbyWith(rounds: unknown[]) {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url.endsWith("/heartbeat/")) return json({ expires_at: "2026-01-01T00:30:00Z" });
      if (url.startsWith("/api/problems/") || url.startsWith("/api/bot-steps/") || url.startsWith("/api/accounts/")) return json([]);
      return json({ allocation: 63, wargame: "w1", slot: 1, ready: true, expires_at: "2026-01-01T00:30:00Z", closed: null, rounds });
    }));
    return render(
      <SessionContext.Provider value={{ me: learner, loading: false, reload: () => undefined, signedIn: () => undefined }}>
        <RoundLobby params={{ allocation: "63" }} />
      </SessionContext.Provider>,
    );
  }

  it("names an unpublished problem by the title on the round line and offers no second seat to a seated player", async () => {
    lobbyWith([{ round: 70, wargame: "w1", problem: 9, problem_title: "Draft problem", matchup: "atk_vs_bot", phase: "created", players: [human("attack", null), human("defence", "learner-one")] }]);
    expect(await screen.findByText("Draft problem")).toBeTruthy();
    const join = t("home.join_side", { side: "", ro: "" }).trim();
    expect(screen.queryAllByRole("button").filter((button) => button.textContent?.endsWith(join))).toEqual([]);
  });

  it("shows no problem for a pvp round, which opens from the wargame", async () => {
    lobbyWith([{ round: 73, wargame: "w1", problem: null, problem_title: null, matchup: "pvp", phase: "created", players: [human("attack", "learner-two"), human("defence", "learner-one")] }]);
    const row = (await screen.findByText("73")).closest("tr");
    expect(row?.textContent).not.toContain("—");
    expect(row?.textContent).not.toContain(wargameName("w1"));
  });

  it("links a running round to the console of the player's own seat", async () => {
    lobbyWith([{ round: 71, wargame: "w1", problem: null, problem_title: null, matchup: "pvp", phase: "running", players: [human("attack", "learner-two"), human("defence", "learner-one")] }]);
    const link = (await screen.findByText(t("page.defence"))).closest("a");
    expect(link?.getAttribute("href")).toBe("/rounds/71/defence");
    expect(screen.queryByText(t("page.attack"))).toBeNull();
  });

  it("keeps a started round shown as starting, with no start button, while the lobby still reads it created", async () => {
    let reads = 0;
    let started: (() => void) | undefined;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url.endsWith("/heartbeat/")) return json({ expires_at: "2026-01-01T00:30:00Z" });
      if (url.startsWith("/api/problems/") || url.startsWith("/api/bot-steps/") || url.startsWith("/api/accounts/")) return json([]);
      if (url.endsWith("/start/") && init?.method === "POST") {
        await new Promise<void>((done) => { started = done; });
        return json({ round: 75, phase: "running" });
      }
      if (url.startsWith("/api/allocations/")) reads += 1;
      return json({ allocation: 63, wargame: "w1", slot: 1, ready: true, expires_at: "2026-01-01T00:30:00Z", closed: null,
        rounds: [{ round: 75, wargame: "w1", problem: null, problem_title: null, matchup: "pvp", phase: "created", players: [human("attack", "learner-two"), human("defence", "learner-three")] }] });
    }));
    render(
      <SessionContext.Provider value={{ me: learner, loading: false, reload: () => undefined, signedIn: () => undefined }}>
        <RoundLobby params={{ allocation: "63" }} />
      </SessionContext.Provider>,
    );
    fireEvent.click(await screen.findByText(t("lobby.start")));
    await vi.waitFor(() => expect(started).toBeDefined());
    const before = reads;
    started?.();
    await vi.waitFor(() => expect(reads).toBeGreaterThan(before));
    await settle();
    expect(screen.getByText(tFor("phase", "starting"))).toBeTruthy();
    expect(screen.queryByText(t("lobby.start"))).toBeNull();
  });

  it("takes a seated learner to their console as soon as the round they started runs", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url.endsWith("/heartbeat/")) return json({ expires_at: "2026-01-01T00:30:00Z" });
      if (url.startsWith("/api/problems/") || url.startsWith("/api/bot-steps/") || url.startsWith("/api/accounts/")) return json([]);
      if (url.endsWith("/start/") && init?.method === "POST") return json({ round: 76, phase: "running" });
      return json({ allocation: 64, wargame: "w1", slot: 1, ready: true, objective_fallen: false, opened: "2026-01-01T00:00:00Z", closed_reason: "", expires_at: "2026-01-01T00:30:00Z", closed: null,
        rounds: [{ round: 76, wargame: "w1", problem: null, problem_title: null, matchup: "pvp", phase: "created", players: [human("attack", "learner-two"), human("defence", "learner-one")] }] });
    }));
    render(
      <SessionContext.Provider value={{ me: learner, loading: false, reload: () => undefined, signedIn: () => undefined }}>
        <RoundLobby params={{ allocation: "64" }} />
      </SessionContext.Provider>,
    );
    fireEvent.click(await screen.findByText(t("lobby.start")));
    await vi.waitFor(() => expect(location.pathname).toBe("/rounds/76/defence"));
  });

  it("shows a round whose end was asked as ending, with no second end button, after a reload", async () => {
    lobbyWith([{ round: 74, wargame: "w1", problem: null, problem_title: null, matchup: "pvp", phase: "running", ending: true, players: [human("attack", "learner-two"), human("defence", "learner-one")] }]);
    expect(await screen.findByText(tFor("phase", "ending"))).toBeTruthy();
    expect(screen.queryByText(t("lobby.end"))).toBeNull();
  });
});

describe("RoundLobby problem body", () => {
  it("shows the chosen problem's body as text with its line breaks, never as markup", async () => {
    const body = "Situation line\nGoal <b>line</b>";
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url.endsWith("/heartbeat/")) return json({ expires_at: "2026-01-01T00:30:00Z" });
      if (url.startsWith("/api/bot-steps/") || url.startsWith("/api/accounts/")) return json([]);
      if (url === "/api/problems/7/") return json({ id: 7, wargame: "w1", side: "both", title: "Sample problem", summary: "Short summary", matchups: ["def_vs_bot"], bot_steps: [], body });
      if (url.startsWith("/api/problems/")) return json([{ id: 7, wargame: "w1", side: "both", title: "Sample problem", summary: "Short summary", matchups: ["def_vs_bot"], bot_steps: [] }]);
      return json({ allocation: 65, wargame: "w1", slot: 1, ready: true, expires_at: "2026-01-01T00:30:00Z", closed: null, rounds: [] });
    }));
    render(<RoundLobby params={{ allocation: "65" }} />);
    (await screen.findByLabelText(tFor("matchup", "def_vs_bot"))).click();
    const shown = await screen.findByText((_, node) => node?.classList.contains("prose") === true && node.textContent === body);
    expect(shown.querySelector("b")).toBeNull();
    expect(screen.getByText(t("lobby.problem_body"))).toBeTruthy();
    expect(new URLSearchParams(location.search).get("matchup")).toBe("def_vs_bot");
  });
});

describe("RoundLobby asked problem", () => {
  it("opens with the problem the home card asked for and the matchup its side plays", async () => {
    localStorage.clear();
    history.replaceState(null, "", "/allocations/65?problem=7");
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url.endsWith("/heartbeat/")) return json({ expires_at: "2026-01-01T00:30:00Z" });
      if (url.startsWith("/api/bot-steps/") || url.startsWith("/api/accounts/")) return json([]);
      if (url === "/api/problems/7/") return json({ id: 7, wargame: "w1", side: "defence", title: "Asked problem", summary: "", matchups: ["def_vs_bot"], bot_steps: [], body: "Asked body" });
      if (url.startsWith("/api/problems/")) return json([
        { id: 6, wargame: "w1", side: "attack", title: "Other problem", summary: "", matchups: ["atk_vs_bot"], bot_steps: [] },
        { id: 7, wargame: "w1", side: "defence", title: "Asked problem", summary: "", matchups: ["def_vs_bot"], bot_steps: [] },
      ]);
      return json({ allocation: 65, wargame: "w1", slot: 1, ready: true, expires_at: "2026-01-01T00:30:00Z", closed: null, rounds: [] });
    }));
    render(<RoundLobby params={{ allocation: "65" }} />);
    expect(await screen.findByText("Asked body")).toBeTruthy();
    expect((screen.getByLabelText(tFor("matchup", "def_vs_bot")) as HTMLInputElement).checked).toBe(true);
    history.replaceState(null, "", "/");
  });
});

describe("RoundLobby next round", () => {
  it("opens with the matchup and bot level the result page asked for, over the problem's own default", async () => {
    history.replaceState(null, "", "/allocations/65?problem=7&matchup=def_vs_bot&step=3");
    const pace = { window_s: 60, per_window: 1 };
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url.endsWith("/heartbeat/")) return json({ expires_at: "2026-01-01T00:30:00Z" });
      if (url.startsWith("/api/accounts/")) return json([]);
      if (url.startsWith("/api/bot-steps/")) return json(["2", "3"].map((id) => ({ id, attack: { pace }, defence: { pace } })));
      if (url === "/api/problems/7/") return json({ id: 7, wargame: "w1", side: "attack", title: "Asked problem", summary: "", matchups: ["atk_vs_bot", "def_vs_bot"], bot_steps: ["2", "3"], body: "Asked body" });
      if (url.startsWith("/api/problems/")) return json([
        { id: 7, wargame: "w1", side: "attack", title: "Asked problem", summary: "", matchups: ["atk_vs_bot", "def_vs_bot"], bot_steps: ["2", "3"] },
      ]);
      return json({ allocation: 65, wargame: "w1", slot: 1, ready: true, expires_at: "2026-01-01T00:30:00Z", closed: null, rounds: [] });
    }));
    render(<RoundLobby params={{ allocation: "65" }} />);
    expect(await screen.findByText("Asked body")).toBeTruthy();
    expect((screen.getByLabelText(tFor("matchup", "def_vs_bot")) as HTMLInputElement).checked).toBe(true);
    const step = (id: string) => document.querySelector<HTMLInputElement>(`input[name="step-attack"][value="${id}"]`);
    await vi.waitFor(() => expect(step("3")?.checked).toBe(true));
    expect(step("2")?.checked).toBe(false);
    expect(document.body.textContent).toContain("공격 행동 1분에 1회");
    history.replaceState(null, "", "/");
  });
});

describe("result next round", () => {
  it("links the next round on the same range with the round's problem, matchup and bot level", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/rounds/82/") {
        return json({ round: 82, allocation: 9, wargame: "w1", problem: 7, matchup: "def_vs_bot", phase: "ended", players: [
          { side: "attack", client: "bot", username: null, bot_name: "b", step: "3", bot_run: null, left_of_round_s: null },
          { side: "defence", client: "human", username: "learner-one", bot_name: "", step: "", bot_run: null, left_of_round_s: null },
        ], started: null, ends_at: null, ended: null, end_reason: "ended_by_operator", operated: true });
      }
      if (url === "/api/problems/7/") return json({ id: 7, wargame: "w1", side: "defence", title: "Asked problem", summary: "", matchups: ["def_vs_bot"], bot_steps: ["3"], body: "" });
      if (url === "/api/allocations/9/") return json({ allocation: 9, wargame: "w1", slot: 1, ready: true, expires_at: "2026-01-01T00:30:00Z", closed: null, rounds: [] });
      if (url.startsWith("/api/rounds/82/events/")) return json({ events: [], next: 0 });
      return new Response(JSON.stringify({ errors: [{ path: "", code: "round_running" }] }), { status: 409, headers: { "Content-Type": "application/json" } });
    }));
    render(<Result params={{ round: "82" }} />);
    const next = await screen.findByText(t("result.next_round"));
    expect(next.closest("a")?.getAttribute("href")).toBe("/allocations/9?problem=7&matchup=def_vs_bot&step=3&defence=learner-one");
  });

  it("carries both players of a 1:1 round to the next round on the same range", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/rounds/83/") {
        return json({ round: 83, allocation: 9, wargame: "w1", problem: null, matchup: "pvp", phase: "ended", players: [
          { side: "attack", client: "human", username: "red-one", bot_name: "", step: "", bot_run: null, left_of_round_s: null },
          { side: "defence", client: "human", username: "blue-one", bot_name: "", step: "", bot_run: null, left_of_round_s: null },
        ], started: null, ends_at: null, ended: null, end_reason: "ended_by_operator", operated: true });
      }
      if (url === "/api/allocations/9/") return json({ allocation: 9, wargame: "w1", slot: 1, ready: true, objective_fallen: false, opened: "2026-01-01T00:00:00Z", closed_reason: "", expires_at: "2026-01-01T00:30:00Z", closed: null, rounds: [] });
      if (url.startsWith("/api/rounds/83/events/")) return json({ events: [], next: 0 });
      return new Response(JSON.stringify({ errors: [{ path: "", code: "round_running" }] }), { status: 409, headers: { "Content-Type": "application/json" } });
    }));
    render(<Result params={{ round: "83" }} />);
    const next = await screen.findByText(t("result.next_round"));
    expect(next.closest("a")?.getAttribute("href")).toBe("/allocations/9?matchup=pvp&attack=red-one&defence=blue-one");
  });

  it("offers returning the range instead of a next round once an objective on it has fallen", async () => {
    const posts: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (init?.method === "POST") {
        posts.push(url);
        return json({ allocation: 9, wargame: "w2", slot: 1, ready: true, objective_fallen: true, expires_at: "2026-01-01T00:30:00Z", closed: "2026-01-01T00:10:00Z", rounds: [] });
      }
      if (url === "/api/rounds/84/") {
        return json({ round: 84, allocation: 9, wargame: "w2", problem: null, matchup: "pvp", phase: "ended", players: [],
          started: null, ends_at: null, ended: null, end_reason: "ended_by_operator", operated: true });
      }
      if (url === "/api/allocations/9/") return json({ allocation: 9, wargame: "w2", slot: 1, ready: true, objective_fallen: true, expires_at: "2026-01-01T00:30:00Z", closed: null, rounds: [] });
      if (url.startsWith("/api/rounds/84/events/")) return json({ events: [], next: 0 });
      return new Response(JSON.stringify({ errors: [{ path: "", code: "round_running" }] }), { status: 409, headers: { "Content-Type": "application/json" } });
    }));
    history.replaceState(null, "", "/rounds/84/result");
    render(<Result params={{ round: "84" }} />);
    expect(await screen.findByText(t("lobby.close"))).toBeTruthy();
    expect(screen.queryByText(t("error.objective_fallen"))).toBeNull();
    expect(screen.queryByText(t("result.next_round"))).toBeNull();
    fireEvent.click(screen.getByText(t("lobby.close")));
    fireEvent.click(screen.getByText(t("lobby.close_confirm")));
    await vi.waitFor(() => expect(location.pathname).toBe("/"));
    expect(posts).toEqual(["/api/allocations/9/close/"]);
  });
});

describe("result page reads", () => {
  it("paints the score as soon as it arrives, before the range's own read answers", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/rounds/86/") {
        return json({ round: 86, allocation: 9, wargame: "w1", problem: null, matchup: "pvp", phase: "ended", players: [],
          started: null, ends_at: null, ended: null, end_reason: "ended_by_operator", operated: true });
      }
      if (url === "/api/allocations/9/") return new Promise<Response>(() => undefined);
      if (url === "/api/rounds/86/score/") return json(score);
      if (url.startsWith("/api/rounds/86/events/")) return json({ events: [], next: 0 });
      return json({});
    }));
    render(<Result params={{ round: "86" }} />);
    expect(await screen.findByText(t("round.name", { round: 86 }))).toBeTruthy();
    await vi.waitFor(() => expect(document.querySelector(".page-body table")).not.toBeNull());
    expect(screen.queryByText(t("result.next_round"))).toBeNull();
  });
});

describe("RoundLobby rules under a problem", () => {
  function answering(wargame: string) {
    history.replaceState(null, "", "/allocations/66?problem=31&matchup=def_vs_bot");
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url.endsWith("/heartbeat/")) return json({ expires_at: "2026-01-01T00:30:00Z" });
      if (url.startsWith("/api/problems/31/")) return json({ id: 31, wargame, title: "Hold", summary: "Situation lead", body: "Situation body", side: "defence", matchups: ["def_vs_bot"], bot_steps: ["1"] });
      if (url.startsWith("/api/problems/")) return json([{ id: 31, wargame, title: "Hold", summary: "Situation lead", side: "defence", matchups: ["def_vs_bot"], bot_steps: ["1"] }]);
      if (url.startsWith("/api/bot-steps/") || url.startsWith("/api/accounts/") || url.startsWith("/api/wargames/")) return json([]);
      return json({ allocation: 66, wargame, slot: 1, ready: true, objective_fallen: false, expires_at: "2026-01-01T00:30:00Z", closed: null, rounds: [],
        objectives: [{ key: "board-auth-user-admin", name: "Admin account" }] });
    }));
  }

  it("shows the wargame's objectives and the platform's mistake rule under a problem's situation, so no problem text restates them (user-orders #225)", async () => {
    rememberWargames([{ id: "w1", customers: true }]);
    answering("w1");
    render(<RoundLobby params={{ allocation: "66" }} />);
    expect(await screen.findByText("Situation body")).toBeTruthy();
    expect(screen.getByText("Admin account")).toBeTruthy();
    expect(screen.getByText(t("lobby.mistake_rule"))).toBeTruthy();
  });

  it("states no mistake rule for a wargame no customer uses, where no mistake is counted", async () => {
    rememberWargames([{ id: "w9", customers: false }]);
    answering("w9");
    render(<RoundLobby params={{ allocation: "66" }} />);
    expect(await screen.findByText("Situation body")).toBeTruthy();
    expect(screen.getByText("Admin account")).toBeTruthy();
    expect(screen.queryByText(t("lobby.mistake_rule"))).toBeNull();
  });
});

describe("RoundLobby seats asked", () => {
  it("names the players the result page carried in their seats", async () => {
    rememberWargames([{ id: "w1", customers: true }]);
    history.replaceState(null, "", "/allocations/65?matchup=pvp&attack=red-one&defence=blue-one");
    const posted: unknown[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url.endsWith("/heartbeat/")) return json({ expires_at: "2026-01-01T00:30:00Z" });
      if (url.endsWith("/rounds/") && init?.method === "POST") {
        posted.push(JSON.parse(String(init.body)));
        return new Response(JSON.stringify({ round: 80, players: [], bot_tokens: {} }), { status: 201, headers: { "Content-Type": "application/json" } });
      }
      if (url.startsWith("/api/problems/") || url.startsWith("/api/bot-steps/") || url.startsWith("/api/accounts/")) return json([]);
      return json({ allocation: 65, wargame: "w1", slot: 1, ready: true, expires_at: "2026-01-01T00:30:00Z", closed: null, rounds: [] });
    }));
    render(<RoundLobby params={{ allocation: "65" }} />);
    const submit = (await screen.findByText(t("lobby.create_submit"))).closest("button");
    await vi.waitFor(() => expect(submit?.disabled).toBe(false));
    expect(screen.getByText(t("lobby.mistake_rule"))).toBeTruthy();
    expect(screen.queryByText("준비됨")).toBeNull();
    expect(document.querySelector(".hero-titled .badge")).toBeNull();
    submit?.click();
    await vi.waitFor(() => expect(posted).toEqual([{ matchup: "pvp", players: { attack: { username: "red-one" }, defence: { username: "blue-one" } } }]));
    history.replaceState(null, "", "/");
  });
});

describe("RoundLobby round create", () => {
  it("counts the seconds on the button from the click until the range read shows the new round", async () => {
    history.replaceState(null, "", "/allocations/67");
    let answerCreate: (() => void) | undefined;
    let created = false;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url.endsWith("/heartbeat/")) return json({ expires_at: "2026-01-01T00:30:00Z" });
      if (url.endsWith("/rounds/") && init?.method === "POST") {
        await new Promise<void>((done) => { answerCreate = done; });
        created = true;
        return new Response(JSON.stringify({ round: 81, players: [], bot_tokens: {} }), { status: 201, headers: { "Content-Type": "application/json" } });
      }
      if (url.startsWith("/api/problems/") || url.startsWith("/api/bot-steps/") || url.startsWith("/api/accounts/")) return json([]);
      return json({ allocation: 67, wargame: "w1", slot: 1, ready: true, expires_at: "2026-01-01T00:30:00Z", closed: null,
        rounds: created ? [{ round: 81, phase: "created", matchup: "pvp", problem: null, players: [] }] : [] });
    }));
    render(<RoundLobby params={{ allocation: "67" }} />);
    const submit = (await screen.findByText(t("lobby.create_submit"))).closest("button");
    await vi.waitFor(() => expect(submit?.disabled).toBe(false));
    submit?.click();
    expect(await screen.findByText(t("lobby.creating_elapsed", { seconds: 0 }))).toBeTruthy();
    answerCreate?.();
    await vi.waitFor(() => expect(screen.queryByText(t("lobby.creating_elapsed", { seconds: 0 }))).toBeNull());
    history.replaceState(null, "", "/");
  });
});

describe("RoundLobby creator's seat", () => {
  const ACCOUNTS = [{ username: "blue-one" }, { username: "learner-one" }, { username: "red-one" }];

  function lobbyAnswering(allocation: number, posted: unknown[]) {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url.endsWith("/heartbeat/")) return json({ expires_at: "2026-01-01T00:30:00Z" });
      if (url.endsWith("/rounds/") && init?.method === "POST") {
        posted.push(JSON.parse(String(init.body)));
        return new Response(JSON.stringify({ round: 80, players: [], bot_tokens: {} }), { status: 201, headers: { "Content-Type": "application/json" } });
      }
      if (url.startsWith("/api/accounts/")) return json(ACCOUNTS);
      if (url.startsWith("/api/problems/") || url.startsWith("/api/bot-steps/")) return json([]);
      return json({ allocation, wargame: "w1", slot: 1, ready: true, expires_at: "2026-01-01T00:30:00Z", closed: null, rounds: [] });
    }));
  }

  function renderAsLearner(allocation: number) {
    render(
      <SessionContext.Provider value={{ me: { user: "learner-one", approved: true, is_staff: false, must_change_password: false }, loading: false, reload: () => undefined, signedIn: () => undefined }}>
        <RoundLobby params={{ allocation: String(allocation) }} />
      </SessionContext.Provider>,
    );
  }

  const seatSelect = (side: "attack" | "defence") => screen.getByLabelText<HTMLSelectElement>(t(`col.${side}_player`));

  it("seats a learner who opens a 1:1 round in the seat they pick from the account list, and sends that name", async () => {
    history.replaceState(null, "", "/allocations/65");
    const posted: unknown[] = [];
    lobbyAnswering(65, posted);
    renderAsLearner(65);
    const submit = (await screen.findByText(t("lobby.create_submit"))).closest("button");
    await vi.waitFor(() => expect(submit?.disabled).toBe(false));
    await vi.waitFor(() => expect([...seatSelect("attack").options].map((option) => option.value)).toEqual(["", "blue-one", "learner-one", "red-one"]));
    expect(seatSelect("attack").value).toBe("learner-one");
    expect(seatSelect("defence").value).toBe("");
    expect(document.querySelector("input.input")).toBeNull();
    submit?.click();
    await vi.waitFor(() => expect(posted).toEqual([{ matchup: "pvp", players: { attack: { username: "learner-one" }, defence: { open: true } } }]));
    fireEvent.change(seatSelect("defence"), { target: { value: "learner-one" } });
    await vi.waitFor(() => expect(seatSelect("attack").value).toBe(""));
    const again = (await screen.findByText(t("lobby.create_submit"))).closest("button");
    await vi.waitFor(() => expect(again?.disabled).toBe(false));
    again?.click();
    await vi.waitFor(() => expect(posted[1]).toEqual({ matchup: "pvp", players: { attack: { open: true }, defence: { username: "learner-one" } } }));
    history.replaceState(null, "", "/");
  });

  it("names the other seat's player by picking an account, and keeps 비워 두기 as the first choice", async () => {
    history.replaceState(null, "", "/allocations/66");
    const posted: unknown[] = [];
    lobbyAnswering(66, posted);
    renderAsLearner(66);
    const submit = (await screen.findByText(t("lobby.create_submit"))).closest("button");
    await vi.waitFor(() => expect(submit?.disabled).toBe(false));
    await vi.waitFor(() => expect(seatSelect("defence").options.length).toBe(4));
    expect(seatSelect("defence").options[0]?.textContent).toBe(t("lobby.player_kind.open"));
    fireEvent.change(seatSelect("defence"), { target: { value: "red-one" } });
    submit?.click();
    await vi.waitFor(() => expect(posted).toEqual([{ matchup: "pvp", players: { attack: { username: "learner-one" }, defence: { username: "red-one" } } }]));
    history.replaceState(null, "", "/");
  });

  it("offers a learner no other account for the one human seat of a bot round, even when the link names one", async () => {
    history.replaceState(null, "", "/allocations/68?problem=7&matchup=def_vs_bot&defence=red-one");
    const problem = { id: 7, wargame: "w1", side: "defence", title: "Asked problem", summary: "", matchups: ["def_vs_bot"], bot_steps: ["1"] };
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url.endsWith("/heartbeat/")) return json({ expires_at: "2026-01-01T00:30:00Z" });
      if (url.startsWith("/api/accounts/")) return json(ACCOUNTS);
      if (url === "/api/problems/7/") return json({ ...problem, body: "" });
      if (url.startsWith("/api/problems/")) return json([problem]);
      if (url.startsWith("/api/bot-steps/")) return json([]);
      return json({ allocation: 68, wargame: "w1", slot: 1, ready: true, expires_at: "2026-01-01T00:30:00Z", closed: null, rounds: [] });
    }));
    renderAsLearner(68);
    await vi.waitFor(() => expect((screen.getByLabelText(tFor("matchup", "def_vs_bot")) as HTMLInputElement).checked).toBe(true));
    await vi.waitFor(() => expect(screen.getByText("learner-one")).toBeTruthy());
    expect(screen.queryByLabelText(t("col.defence_player"))).toBeNull();
    expect(screen.queryByText("red-one")).toBeNull();
    history.replaceState(null, "", "/");
  });
});

describe("RoundLobby return", () => {
  it("shows the range and its running round as being returned until the close answers", async () => {
    history.replaceState(null, "", "/allocations/67");
    let answer: (value: Response) => void = () => undefined;
    const round = { round: 85, wargame: "w1", problem: null, problem_title: null, matchup: "pvp", phase: "running", ending: false,
      players: [{ side: "attack", client: "human", username: "a", bot_name: "", step: "", bot_run: null, left_of_round_s: null },
        { side: "defence", client: "human", username: "b", bot_name: "", step: "", bot_run: null, left_of_round_s: null }] };
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/close/") && init?.method === "POST") return new Promise<Response>((resolve) => { answer = resolve; });
      if (url.includes("/events/")) return Promise.resolve(json({ events: [], next: 0 }));
      if (url.endsWith("/heartbeat/")) return Promise.resolve(json({ expires_at: "2026-01-01T00:30:00Z" }));
      if (url.startsWith("/api/problems/") || url.startsWith("/api/bot-steps/") || url.startsWith("/api/accounts/")) return Promise.resolve(json([]));
      return Promise.resolve(json({ allocation: 67, wargame: "w1", slot: 1, ready: true, expires_at: "2026-01-01T00:30:00Z", closed: null, rounds: [round] }));
    }));
    render(<RoundLobby params={{ allocation: "67" }} />);
    expect(await screen.findByText(tFor("phase", "running"))).toBeTruthy();
    fireEvent.click(screen.getByText(t("lobby.close")));
    expect(screen.getByText(t("lobby.close_warning_running", { round: 85 }))).toBeTruthy();
    fireEvent.click(screen.getByText(t("lobby.close_confirm")));
    expect(await screen.findByText(t("lobby.closing_elapsed", { seconds: 0 }))).toBeTruthy();
    expect(screen.getAllByText(t("lobby.closing_elapsed", { seconds: 0 })).length).toBe(1);
    expect(screen.getByText(tFor("phase", "ending"))).toBeTruthy();
    expect(screen.queryByText(tFor("phase", "running"))).toBeNull();
    answer(json({ allocation: 67, wargame: "w1", slot: 1, ready: true, expires_at: "2026-01-01T00:30:00Z", closed: "2026-01-01T00:10:00Z", rounds: [] }));
    await vi.waitFor(() => expect(location.pathname).toBe("/"));
  });
});

describe("home seats", () => {
  it("links only the signed-in player's own seats, not the opponent's", () => {
    const line = { round: 9, wargame: "w1", problem: null, problem_title: null, matchup: "pvp", phase: "running", players: [
      { side: "attack", client: "human", username: "operator", bot_name: "", step: "", bot_run: null, left_of_round_s: null },
      { side: "defence", client: "human", username: "learner-one", bot_name: "", step: "", bot_run: null, left_of_round_s: null },
    ] } as Parameters<typeof mySides>[0];
    expect(mySides(line, "learner-one")).toEqual(["defence"]);
    expect(mySides(line, undefined)).toEqual([]);
  });
});

describe("RoundLobby start", () => {
  it("keeps the start shut while a human seat has no player, and a bot seat counts as filled", () => {
    const line = (username: string | null) => ({ players: [
      { side: "attack", client: "bot", username: null }, { side: "defence", client: "human", username },
    ] }) as unknown as Parameters<typeof openSeat>[0];
    expect(openSeat(line(null))).toBe(true);
    expect(openSeat(line("learner-one"))).toBe(false);
  });
});

describe("Home range open with every range taken", () => {
  it("says at once that every range is taken and asks for nothing more", async () => {
    history.replaceState(null, "", "/");
    const asked: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      asked.push(`${init?.method ?? "GET"} ${String(input)}`);
      return new Response(JSON.stringify({ errors: [{ path: "", code: "range_quota_full" }] }), { status: 503, headers: { "Content-Type": "application/json" } });
    }));
    render(<ProblemTiles catalogue={{ wargames: [{ wargame: "w2", rounds: [] }] }} />);
    fireEvent.click(screen.getByText(t("home.open_range")));
    await vi.waitFor(() => expect(screen.getByText(t("error.range_quota_full"))).toBeTruthy());
    expect(asked).toEqual(["POST /api/allocations/"]);
    expect(location.pathname).toBe("/");
  });
});

describe("RoundLobby while its range is built", () => {
  const building = (closed: string | null, closedReason: string, ready = () => false) => {
    const reads: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/heartbeat/") && init?.method === "POST") return json({ expires_at: "2026-01-01T00:05:00Z" });
      if (url.startsWith("/api/problems/") || url.startsWith("/api/bot-steps/") || url.startsWith("/api/accounts/")) return json([]);
      reads.push(url);
      return json({ allocation: 70, wargame: "w1", slot: 1, ready: ready(), opened: "2026-01-01T00:00:00Z", expires_at: "2026-01-01T00:05:00Z",
        closed, closed_reason: closedReason, rounds: [] });
    }));
    return reads;
  };

  it("shows the time since the press beside 준비 중 and reads the range again only when its stream says the build moved", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval", "Date"] });
    vi.setSystemTime(Date.parse("2026-01-01T00:03:12Z"));
    let built = false;
    const reads = building(null, "", () => built);
    render(<RoundLobby params={{ allocation: "70" }} />);
    await vi.waitFor(() => expect(screen.getByText(t("lobby.preparing_elapsed", { elapsed: "03:12" }))).toBeTruthy());
    await vi.waitFor(() => expect(FakeEventSource.liveAt(allocationStream(70))).toBeTruthy());
    const before = reads.length;
    await vi.advanceTimersByTimeAsync(60_000);
    expect(reads.length).toBe(before);
    built = true;
    sayOn(allocationStream(70), { ready: true, closed: false, settled: false });
    await vi.waitFor(() => expect(reads.length).toBe(before + 1));
    await vi.waitFor(() => expect(screen.queryByText((text) => text.startsWith(t("lobby.preparing_elapsed", { elapsed: "" }).trim()))).toBeNull());
    expect(FakeEventSource.at(allocationStream(70)).every((one) => one.closed)).toBe(true);
  });

  it("says the range was not built once its allocation closed for that", async () => {
    building("2026-01-01T00:04:00Z", "range_build_failed");
    render(<RoundLobby params={{ allocation: "70" }} />);
    await vi.waitFor(() => expect(screen.getByText(t("lobby.build_failed"))).toBeTruthy());
    expect(screen.queryByText((text) => text.startsWith(t("lobby.preparing_elapsed", { elapsed: "" }).trim()))).toBeNull();
  });
});

describe("Home range open", () => {
  it("sends one open however fast the button is pressed twice", async () => {
    const posts: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (init?.method === "POST") posts.push(String(input));
      await new Promise((resolve) => setTimeout(resolve, 20));
      return new Response(JSON.stringify({ allocation: 626, wargame: "w2", slot: 4, ready: true, expires_at: "2026-01-01T00:30:00Z", closed: null }),
        { status: 201, headers: { "Content-Type": "application/json" } });
    }));
    render(<ProblemTiles catalogue={{ wargames: [{ wargame: "w2", rounds: [] }] }} />);
    const button = screen.getByText(t("home.open_range"));
    fireEvent.click(button);
    fireEvent.click(button);
    await vi.waitFor(() => expect(location.pathname).toBe("/allocations/626"));
    expect(posts).toEqual(["/api/allocations/"]);
  });

  it("sends no second open from a page shown again while the first is still under way", async () => {
    history.replaceState(null, "", "/");
    const posts: string[] = [];
    let answer: () => void = () => undefined;
    const answered = new Promise<void>((resolve) => { answer = resolve; });
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (init?.method === "POST") posts.push(String(input));
      await answered;
      return new Response(JSON.stringify({ allocation: 627, wargame: "w2", slot: 4, ready: true, expires_at: "2026-01-01T00:30:00Z", closed: null }),
        { status: 201, headers: { "Content-Type": "application/json" } });
    }));
    const catalogue = { wargames: [{ wargame: "w2", rounds: [] }] };
    const first = render(<ProblemTiles catalogue={catalogue} />);
    fireEvent.click(screen.getByText(t("home.open_range")));
    await settle();
    first.unmount();

    render(<ProblemTiles catalogue={catalogue} />);
    fireEvent.click(screen.getByText(t("home.open_range")));
    await settle();
    answer();
    await settle();

    expect(posts).toEqual(["/api/allocations/"]);
  });
});

describe("Home range open across a page shown again", () => {
  it("moves to the range once it exists, though the page was shown again while the open was under way", async () => {
    history.replaceState(null, "", "/");
    let answer: () => void = () => undefined;
    const answered = new Promise<void>((resolve) => { answer = resolve; });
    vi.stubGlobal("fetch", vi.fn(async () => {
      await answered;
      return new Response(JSON.stringify({ allocation: 888, wargame: "w1", slot: 2, ready: true, expires_at: "2026-01-01T00:30:00Z", closed: null }),
        { status: 201, headers: { "Content-Type": "application/json" } });
    }));
    const catalogue = { wargames: [{ wargame: "w1", rounds: [] }] };
    const first = render(<ProblemTiles catalogue={catalogue} />);
    fireEvent.click(screen.getByText(t("home.open_range")));
    await settle();
    first.unmount();
    render(<ProblemTiles catalogue={catalogue} />);

    answer();

    await vi.waitFor(() => expect(location.pathname).toBe("/allocations/888"));
    await vi.waitFor(() => expect(screen.getByText(t("home.open_range")).closest("button")?.disabled).toBe(false));
  });
});

describe("Home range open with a lost answer", () => {
  it("moves to the range the platform made though the answer to the open never arrived", async () => {
    history.replaceState(null, "", "/");
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (init?.method === "POST") return new Response("<html>502 Bad Gateway</html>", { status: 502, headers: { "Content-Type": "text/html" } });
      if (String(input) === "/api/allocations/") return json([{ allocation: 889, wargame: "w1", slot: 2, ready: true, objective_fallen: false, opened: "2026-01-01T00:00:00Z", closed_reason: "", expires_at: "2026-01-01T00:30:00Z", closed: null }]);
      return json([]);
    }));
    render(<ProblemTiles catalogue={{ wargames: [{ wargame: "w1", rounds: [] }] }} />);

    fireEvent.click(screen.getByText(t("home.open_range")));

    await vi.waitFor(() => expect(location.pathname).toBe("/allocations/889"));
  });
});

describe("Home held range", () => {
  it("lists in 내 자리 a range the learner holds with no round, with a way back to it", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/allocations/") return json([{ allocation: 625, wargame: "w2", slot: 4, ready: true, expires_at: "2026-01-01T00:30:00Z", closed: null, ended_rounds: 0 }]);
      return json([]);
    }));
    render(<Home params={{}} />);
    const back = await screen.findByText(t("home.held_range.back"));
    expect(back.closest("a")?.getAttribute("href")).toBe("/allocations/625");
    expect(screen.getByText(t("home.held_range"))).toBeTruthy();
  });

  it("names how many rounds ended in a held range instead of calling it a range with no round", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/allocations/") return json([{ allocation: 626, wargame: "w2", slot: 4, ready: true, expires_at: "2026-01-01T00:30:00Z", closed: null, ended_rounds: 2 }]);
      return json([]);
    }));
    render(<Home params={{}} />);
    expect(await screen.findByText(t("home.held_range.ended", { count: 2 }))).toBeTruthy();
    expect(screen.queryByText(t("home.held_range"))).toBeNull();
  });
});

describe("Home for any approved learner", () => {
  it("lists every bot problem under the hero with its illustration, in tiles with a colour band and an icon", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/problems/") return json([{ id: 3, wargame: "w1", side: "defence", title: "p3", summary: "", matchups: ["def_vs_bot"], bot_steps: ["1"] }]);
      if (url === "/api/wargames/") return json([{ id: "w1", name: "First wargame", lead: "", about: "", host: "w1.range.fsl.aps.or.kr" }]);
      return json([]);
    }));
    const page = render(
      <SessionContext.Provider value={{ me: { user: "pvp-defender", is_staff: false, must_change_password: false, approved: true } as never, loading: false, reload: () => undefined, signedIn: () => undefined }}>
        <Home params={{}} />
      </SessionContext.Provider>,
    );
    expect(await screen.findByText("p3")).toBeTruthy();
    for (const shown of [".hero", ".hero-art", ".tile-band", ".tile-icon"]) expect(page.container.querySelector(shown)).not.toBeNull();
    expect(page.container.querySelector(".hero-stats")).toBeNull();
    expect(page.container.textContent).toContain(t("home.target"));
  });
});

describe("RoundLobby create", () => {
  it("opens a pvp round from the wargame with no problem", async () => {
    const posted: unknown[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url.endsWith("/heartbeat/")) return json({ expires_at: "2026-01-01T00:30:00Z" });
      if (url.endsWith("/rounds/") && init?.method === "POST") {
        posted.push(JSON.parse(String(init.body)));
        return new Response(JSON.stringify({ round: 80, players: [], bot_tokens: {} }), { status: 201, headers: { "Content-Type": "application/json" } });
      }
      if (url.startsWith("/api/problems/") || url.startsWith("/api/bot-steps/") || url.startsWith("/api/accounts/")) return json([]);
      return json({ allocation: 65, wargame: "w1", slot: 1, ready: true, expires_at: "2026-01-01T00:30:00Z", closed: null, rounds: [] });
    }));
    render(<RoundLobby params={{ allocation: "65" }} />);
    const submit = (await screen.findByText(t("lobby.create_submit"))).closest("button");
    await vi.waitFor(() => expect(submit?.disabled).toBe(false));
    submit?.click();
    await vi.waitFor(() => expect(posted).toEqual([{ matchup: "pvp", players: { attack: { open: true }, defence: { open: true } } }]));
  });
});

describe("RoundLobby fallen objective", () => {
  it("keeps the create form with its button off and says why once the attacker took an objective", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/heartbeat/")) return json({ expires_at: "2026-01-01T00:30:00Z" });
      if (url.startsWith("/api/problems/") || url.startsWith("/api/bot-steps/") || url.startsWith("/api/accounts/")) return json([]);
      return json({ allocation: 66, wargame: "w2", slot: 4, ready: true, objective_fallen: true, expires_at: "2026-01-01T00:30:00Z", closed: null, ended_rounds: 1, objectives: [],
        rounds: [{ round: 70, wargame: "w2", problem: null, problem_title: null, matchup: "pvp", phase: "ended", ending: false, starting_since: null, players: [] }] });
    }));
    render(<RoundLobby params={{ allocation: "66" }} />);
    const create = await screen.findByRole("button", { name: t("lobby.create_submit") });
    expect((create as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getAllByText(t("error.objective_fallen")).length).toBe(1);
  });
});

describe("RoundLobby start", () => {
  it("says the round is starting while the start call runs", async () => {
    let started: (value: Response) => void = () => undefined;
    const round = { round: 81, wargame: "w1", problem: null, problem_title: null, matchup: "pvp", phase: "created",
      players: [{ side: "attack", client: "human", username: "a", bot_name: "", step: "", bot_run: null, left_of_round_s: null },
        { side: "defence", client: "human", username: "b", bot_name: "", step: "", bot_run: null, left_of_round_s: null }] };
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/start/") && init?.method === "POST") return new Promise<Response>((resolve) => { started = resolve; });
      if (url.includes("/events/")) return Promise.resolve(json({ events: [], next: 0 }));
      if (url.endsWith("/heartbeat/")) return Promise.resolve(json({ expires_at: "2026-01-01T00:30:00Z" }));
      if (url.startsWith("/api/problems/") || url.startsWith("/api/bot-steps/") || url.startsWith("/api/accounts/")) return Promise.resolve(json([]));
      return Promise.resolve(json({ allocation: 66, wargame: "w1", slot: 1, ready: true, expires_at: "2026-01-01T00:30:00Z", closed: null, rounds: [round] }));
    }));
    render(<RoundLobby params={{ allocation: "66" }} />);
    (await screen.findByText(t("lobby.start"))).closest("button")?.click();
    expect(await screen.findByText(t("lobby.starting_elapsed", { seconds: 0 }))).toBeTruthy();
    expect(screen.getByText(tFor("phase", "starting"))).toBeTruthy();
    expect(screen.queryByText(tFor("phase", "created"))).toBeNull();
    started(json({ round: 81, phase: "running" }));
  });
});

describe("console start", () => {
  it("counts the start's seconds in the console header from the press until the round runs", async () => {
    let phase = "created";
    const players = [{ side: "attack", client: "human", username: "a", bot_name: "", step: "", bot_run: null, left_of_round_s: null },
      { side: "defence", client: "human", username: "b", bot_name: "", step: "", bot_run: null, left_of_round_s: null }];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/start/") && init?.method === "POST") {
        phase = "starting";
        return json({ round: 83, phase });
      }
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url.endsWith("/state/")) return json({ phase, objectives: [], origins: [] });
      if (url.includes("/origins/")) return json({ origins: [] });
      return json({ round: 83, wargame: "w1", allocation: null, operated: true, matchup: "pvp", phase, players, ends_at: null, started: null, ending: false, end_reason: "" });
    }));
    render(<RoundHeader round={83} side="attack" />);
    fireEvent.click(await screen.findByRole("button", { name: t("lobby.start") }));
    expect(await screen.findByText(t("lobby.starting_elapsed", { seconds: 0 }))).toBeTruthy();
    expect(screen.queryByRole("button", { name: t("lobby.start") })).toBeNull();
  });
});

describe("bot stopped early", () => {
  const bot = { side: "attack", client: "bot", username: null, bot_name: "claude-code", step: "", bot_run: "finished" };

  it("says in the lobby when the bot stopped before the round ended", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url.endsWith("/heartbeat/")) return json({ expires_at: "2026-01-01T00:30:00Z" });
      if (url.startsWith("/api/problems/") || url.startsWith("/api/bot-steps/") || url.startsWith("/api/accounts/")) return json([]);
      const players = [{ ...bot, left_of_round_s: 600 }, { side: "defence", client: "human", username: "learner-one", bot_name: "", step: "", bot_run: null }];
      return json({ allocation: 64, wargame: "w1", slot: 1, ready: true, expires_at: "2026-01-01T00:30:00Z", closed: null, rounds: [{ round: 72, problem: 9, problem_title: "Problem", matchup: "pve", phase: "running", players }] });
    }));
    render(<RoundLobby params={{ allocation: "64" }} />);
    expect(await screen.findByText(`${tFor("bot_run", "finished")}, ${t("bot.stopped_early")}`)).toBeTruthy();
  });
});

describe("safeNext", () => {
  it("keeps a console path and a site pane path", () => {
    expect(safeNext("/rounds/12/attack")).toBe("/rounds/12/attack");
    expect(safeNext("/site/12/w1.range.fsl.aps.or.kr/posts/1/?q=a")).toBe("/site/12/w1.range.fsl.aps.or.kr/posts/1/?q=a");
  });

  it.each([
    [null],
    ["//evil.example/"],
    ["/\\evil.example/"],
    ["/login/?next=/"],
    ["http://evil.example/site/12/w1.range.fsl.aps.or.kr/"],
    ["javascript:alert(1)"],
  ])("sends %s home", (next) => {
    expect(safeNext(next)).toBe("/");
  });
});

describe("attack console of a wargame that takes no loot", () => {
  it("leaves the loot pane out of the rail and the side column", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/rounds/82/attack/state/") {
        return json({ round: 82, matchup: "pvp", phase: "running", started: null, ends_at: null, end_reason: "",
          brief: { title: "Second wargame", summary: "", body: "" }, target: { public_url: "https://w2.range.fsl.aps.or.kr/", hosts: ["w2.range.fsl.aps.or.kr"] },
          objectives: [], origins: [], remaining: { origin: null, left: 0, total: 0, spent: [] }, takes_loot: false });
      }
      if (url.startsWith("/api/rounds/82/events/")) return json({ events: [], next: 0 });
      return new Response(JSON.stringify({ errors: [{ path: "", code: "not_found" }] }), { status: 404, headers: { "Content-Type": "application/json" } });
    }));
    render(<RoundAttack params={{ round: "82" }} />);
    for (let turn = 0; turn < 4; turn += 1) await settle();
    expect(screen.getAllByRole("tab").map((tab) => tab.textContent)).not.toContain(t("pane.loot"));
    expect(screen.queryByText(t("loot.title"))).toBeNull();
  });
});

describe("attack console's rail", () => {
  it.each([false, true])("holds the Kali terminal, the site, the origins and the loot and no attack case pane (staff %s)", async (isStaff) => {
    const asked: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      asked.push(url);
      if (url === "/api/rounds/84/attack/state/") {
        return json({ round: 84, matchup: "pvp", phase: "running", started: null, ends_at: null, end_reason: "",
          brief: { title: "First wargame", summary: "", body: "" }, target: { public_url: "https://w1.range.fsl.aps.or.kr/", hosts: ["w1.range.fsl.aps.or.kr"] },
          objectives: [], origins: [], remaining: { origin: null, left: 0, total: 0, spent: [] }, takes_loot: true });
      }
      if (url.startsWith("/api/rounds/84/events/")) return json({ events: [], next: 0 });
      return new Response(JSON.stringify({ errors: [{ path: "", code: "not_found" }] }), { status: 404, headers: { "Content-Type": "application/json" } });
    }));
    render(
      <SessionContext.Provider value={{ me: { user: "player", approved: true, is_staff: isStaff, must_change_password: false }, loading: false, reload: () => undefined, signedIn: () => undefined }}>
        <RoundAttack params={{ round: "84" }} />
      </SessionContext.Provider>,
    );
    for (let turn = 0; turn < 4; turn += 1) await settle();
    expect(screen.getAllByRole("tab").map((tab) => tab.textContent)).toEqual([t("pane.terminal_kali"), t("pane.site"), t("pane.origins"), t("pane.loot")]);
    expect(asked.filter((url) => url.includes("/attack/cases/"))).toEqual([]);
    expect(isPaneId("cases")).toBe(false);
  });
});

describe("attack console before the round starts", () => {
  it("shows no spent-origins alarm and no 0 / 0 while the pool is not filled yet", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/rounds/83/attack/state/") {
        return json({ round: 83, matchup: "pvp", phase: "waiting", started: null, ends_at: null, end_reason: "",
          brief: { title: "Second wargame", summary: "", body: "" }, target: { public_url: "https://w2.range.fsl.aps.or.kr/", hosts: ["w2.range.fsl.aps.or.kr"] },
          objectives: [], origins: [], remaining: { origin: null, left: 0, total: 0, spent: [] }, takes_loot: false });
      }
      if (url.startsWith("/api/rounds/83/events/")) return json({ events: [], next: 0 });
      return new Response(JSON.stringify({ errors: [{ path: "", code: "round_not_started" }] }), { status: 409, headers: { "Content-Type": "application/json" } });
    }));
    render(<RoundAttack params={{ round: "83" }} />);
    for (let turn = 0; turn < 4; turn += 1) await settle();
    expect(screen.queryByText(t("error.origins_spent"))).toBeNull();
    expect(screen.queryAllByText("0 / 0")).toEqual([]);
  });
});

describe("forfeit", () => {
  it("takes the player to the round's result page as soon as the forfeit is confirmed", async () => {
    const posts: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (init?.method === "POST") {
        posts.push(url);
        return json({ round: 93, phase: "ended", ended: "2026-01-01T00:10:00Z", reason: "forfeit_attack" });
      }
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url.includes("/score/")) return new Response(JSON.stringify({ errors: [{ path: "", code: "round_running" }] }), { status: 409, headers: { "Content-Type": "application/json" } });
      if (url === "/api/rounds/93/") {
        return json({ round: 93, wargame: "w1", problem: null, matchup: "pvp", phase: "running", ending: false, allocation: null,
          ends_at: null, ended: null, end_reason: "", players: [] });
      }
      return json([]);
    }));
    history.replaceState(null, "", "/rounds/93/attack");
    render(<RoundHeader round={93} side="attack" />);
    fireEvent.click(await screen.findByText(t("round.forfeit")));
    fireEvent.click(screen.getByText(t("round.forfeit_confirm")));
    await vi.waitFor(() => expect(location.pathname + location.search).toBe("/rounds/93/result?side=attack"));
    expect(posts).toEqual(["/api/rounds/93/attack/forfeit/"]);
    history.replaceState(null, "", "/");
  });

  it("shows the round ending the moment the forfeit is confirmed, before the server answers", async () => {
    let answer: (value: Response) => void = () => undefined;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (init?.method === "POST") return new Promise<Response>((resolve) => { answer = resolve; });
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url.includes("/score/")) return new Response(JSON.stringify({ errors: [{ path: "", code: "round_running" }] }), { status: 409, headers: { "Content-Type": "application/json" } });
      if (url === "/api/rounds/97/") {
        return json({ round: 97, wargame: "w1", problem: null, matchup: "pvp", phase: "running", ending: false, allocation: null,
          ends_at: null, ended: null, end_reason: "", players: [] });
      }
      return json([]);
    }));
    history.replaceState(null, "", "/rounds/97/attack");
    render(<RoundHeader round={97} side="attack" />);
    fireEvent.click(await screen.findByText(t("round.forfeit")));
    fireEvent.click(screen.getByText(t("round.forfeit_confirm")));
    expect(await screen.findByText(t("phase.ending"))).toBeTruthy();
    expect(screen.queryByText(t("round.forfeit"))).toBeNull();
    answer(json({ round: 97, phase: "ended", ended: "2026-01-01T00:10:00Z", reason: "forfeit_attack" }));
    await vi.waitFor(() => expect(location.pathname).toBe("/rounds/97/result"));
    history.replaceState(null, "", "/");
  });
});

describe("result of a round still ending", () => {
  it("says it is ending with both tables from the first score read, then shows the judged score, without a reload", async () => {
    const phases = [{ phase: "running", ending: true }, { phase: "ended", ending: false }];
    const scores = [{ ...score, pending: true }, { ...score, pending: false }];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url === "/api/rounds/94/") {
        const now = phases.length > 1 ? phases.shift() : phases[0];
        return json({ round: 94, allocation: 9, wargame: "w1", problem: null, matchup: "pvp", ...now, players: [],
          started: null, ends_at: null, ended: null, end_reason: "forfeit_attack", operated: false });
      }
      if (url.startsWith("/api/rounds/94/score/")) return json(scores.length > 1 ? scores.shift() : scores[0]);
      return json([]);
    }));
    history.replaceState(null, "", "/rounds/94/result?side=attack");
    render(<Result params={{ round: "94" }} />);
    expect((await screen.findAllByText(t("score.pending"))).length).toBeGreaterThan(0);
    expect(screen.queryByText(t("error.round_running"))).toBeNull();
    await vi.waitFor(() => expect(scores).toHaveLength(1));
    expect(await screen.findByText("5.188.10.10")).toBeTruthy();
    sendToRound(94, { id: 1, kind: "round.ended", at: new Date().toISOString(), body: { reason: "forfeit_attack" } });
    expect((await screen.findAllByText(t("score.pending"))).length).toBeGreaterThan(0);
    sendToRound(94, { id: 2, kind: "round.judged", at: new Date().toISOString() });
    await vi.waitFor(() => expect(screen.queryAllByText(t("score.pending"))).toHaveLength(0));
    expect(screen.getAllByText(t("result.objective")).length).toBeGreaterThan(0);
    history.replaceState(null, "", "/");
  });
});

describe("result of a round ended but still reading its end", () => {
  it("shows the end reason, the buttons and the pending score at once while phase is ended and ending is set", async () => {
    const asked: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      asked.push(url);
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url === "/api/rounds/95/") {
        return json({ round: 95, allocation: 9, wargame: "w1", problem: null, matchup: "pvp", phase: "ended", ending: true, players: [],
          started: null, ends_at: null, ended: null, end_reason: "time_limit", operated: false });
      }
      return json({ ...score, pending: true });
    }));
    render(<Result params={{ round: "95" }} />);
    expect(await screen.findByText(t("score.pending"))).toBeTruthy();
    for (let turn = 0; turn < 4; turn += 1) await settle();
    sendToRound(95, { id: 1, kind: "round.ended", at: new Date().toISOString(), body: { reason: "time_limit" } });
    await vi.waitFor(() => expect(asked.filter((url) => url === "/api/rounds/95/").length).toBeGreaterThan(1));
    expect(asked.filter((url) => url.includes("/score/")).length).toBeGreaterThan(0);
    expect(screen.getByText("5.188.10.10")).toBeTruthy();
    expect(screen.getByText(t("end_reason.time_limit"))).toBeTruthy();
  });
});

describe("result of a round the viewer only played", () => {
  it("does not ask for an allocation the viewer does not operate", async () => {
    const asked: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      asked.push(url);
      if (url === "/api/rounds/81/") {
        return json({ round: 81, allocation: 9, wargame: "w1", problem: null, matchup: "pvp", phase: "ended", players: [],
          started: null, ends_at: null, ended: null, end_reason: "ended_by_operator", operated: false });
      }
      if (url.startsWith("/api/rounds/81/events/")) return json({ events: [], next: 0 });
      return new Response(JSON.stringify({ errors: [{ path: "", code: "round_running" }] }), { status: 409, headers: { "Content-Type": "application/json" } });
    }));
    render(<Result params={{ round: "81" }} />);
    for (let turn = 0; turn < 4; turn += 1) await settle();
    expect(asked).toContain("/api/rounds/81/");
    expect(asked.filter((url) => url.startsWith("/api/allocations/"))).toEqual([]);
  });
});

describe("access page VPN profile", () => {
  it("names the attached round only when there is one, and leaves the row out otherwise", async () => {
    const row = { public_key: "pub", server_public_key: "srv", address: "10.200.0.2", port: 51820, endpoint: "range:51820",
      targets: [], created: "2026-01-01T00:00:00Z", attached_round: null as number | null };
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => (String(input) === "/api/vpn/profile/" ? json(row) : json([]))));
    const session = { me: { user: "kim", approved: true, is_staff: false, must_change_password: false }, loading: false, reload: () => undefined, signedIn: () => undefined };
    const view = render(<SessionContext.Provider value={session}><Access params={{}} /></SessionContext.Provider>);
    await screen.findByText("10.200.0.2");
    expect(screen.queryByText(t("access.vpn.attached"))).toBeNull();
    view.unmount();
    row.attached_round = 12;
    render(<SessionContext.Provider value={session}><Access params={{}} /></SessionContext.Provider>);
    expect(await screen.findByText(t("access.vpn.attached"))).toBeTruthy();
    expect(screen.getByText(t("round.name", { round: 12 }))).toBeTruthy();
  });

  it("names the attached range's site by its wargame number and name", async () => {
    const row = { public_key: "pub", server_public_key: "srv", address: "10.200.0.2", port: 51820, endpoint: "range:51820",
      targets: [{ wargame: "w1", url: "https://w1.range.fsl.aps.or.kr/" }], created: "2026-01-01T00:00:00Z", attached_round: 12 };
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => (String(input) === "/api/vpn/profile/" ? json(row) : json([]))));
    rememberWargames([{ id: "w1", name: "First wargame" }]);
    render(<Access params={{}} />);
    expect(await screen.findByText("https://w1.range.fsl.aps.or.kr/")).toBeTruthy();
    expect(screen.getByText("w1 First wargame")).toBeTruthy();
  });
});

describe("access page profile download", () => {
  it("saves the issued profile as a conf file named after the account, only while it is shown", async () => {
    const profile = "[Interface]\nPrivateKey = secret\n";
    const row = { public_key: "pub", server_public_key: "srv", address: "10.200.0.2", port: 51820, endpoint: "range:51820",
      targets: [], created: "2026-01-01T00:00:00Z", attached_round: null };
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/vpn/profile/" && init?.method === "POST") return json({ ...row, profile });
      if (url === "/api/vpn/profile/") return json(row);
      return json([]);
    }));
    const saved: { name: string; blob: Blob }[] = [];
    let made: Blob | undefined;
    vi.stubGlobal("URL", class extends URL {
      static override createObjectURL(blob: Blob): string { made = blob; return "blob:profile"; }
      static override revokeObjectURL(): undefined { return undefined; }
    });
    const clicks = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
      if (made) saved.push({ name: this.download, blob: made });
    });
    render(
      <SessionContext.Provider value={{ me: { user: "kim/a b", approved: true, is_staff: false, must_change_password: false }, loading: false, reload: () => undefined, signedIn: () => undefined }}>
        <Access params={{}} />
      </SessionContext.Provider>,
    );
    for (let turn = 0; turn < 4; turn += 1) await settle();
    expect(screen.queryByText(t("access.vpn.download"))).toBeNull();
    expect(screen.getByText(t("access.vpn.address"))).toBeTruthy();
    fireEvent.click(screen.getByText(t("access.vpn.reissue")));
    fireEvent.click(screen.getByText(t("access.vpn.reissue_confirm")));
    fireEvent.click(await screen.findByText(t("access.vpn.download")));
    expect(screen.queryByText(t("access.vpn.address")), "review r55 S8: the issued profile already shows Address and Endpoint").toBeNull();
    expect(screen.queryByText(t("access.vpn.endpoint"))).toBeNull();
    const [file] = saved;
    expect(saved.map((each) => each.name)).toEqual(["cr-kimab.conf"]);
    expect(file?.blob.type).toBe("text/plain");
    expect(await file?.blob.text()).toBe(profile);
    clicks.mockRestore();
  });

  it("warns before a reissue or revoke and acts only on the second press", async () => {
    const row = { public_key: "pub", server_public_key: "srv", address: "10.200.0.2", port: 51820, endpoint: "range:51820",
      targets: [], created: "2026-01-01T00:00:00Z", attached_round: null };
    const sent: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/vpn/profile/" && init?.method) sent.push(init.method);
      if (url === "/api/vpn/profile/") return json(row);
      return json([]);
    }));
    render(<Access params={{}} />);
    for (let turn = 0; turn < 4; turn += 1) await settle();
    expect(screen.getByText(t("access.vpn.replace_warning"))).toBeTruthy();
    fireEvent.click(screen.getByText(t("access.vpn.reissue")));
    fireEvent.click(screen.getByText(t("access.vpn.revoke")));
    for (let turn = 0; turn < 2; turn += 1) await settle();
    expect(sent.filter((method) => method !== "GET")).toEqual([]);
  });
});

describe("access page after the round ended", () => {
  it("says the SSH access is closed when the terminal read answers ssh null", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/rounds/?mine=true") {
        return json([{ round: 70, allocation: 9, wargame: "w1", problem: null, problem_title: null, matchup: "pvp", phase: "running", ending: false,
          players: [{ side: "attack", client: "human", username: "kim", bot_name: null, step: null, bot_run: null, left_of_round_s: null }] }]);
      }
      if (url === "/api/rounds/70/attack/terminal/") return json({ ws_url: null, ssh: null, remaining: { total: 0 } });
      if (url === "/api/vpn/profile/") return new Response(JSON.stringify({ errors: [{ path: "", code: "not_found" }] }), { status: 404, headers: { "Content-Type": "application/json" } });
      return json([]);
    }));
    render(
      <SessionContext.Provider value={{ me: { user: "kim", approved: true, is_staff: false, must_change_password: false }, loading: false, reload: () => undefined, signedIn: () => undefined }}>
        <Access params={{}} />
      </SessionContext.Provider>,
    );
    expect(await screen.findByText(t("access.ssh.closed"))).toBeTruthy();
    expect(screen.queryByText(t("access.ssh.config"))).toBeNull();
  });
});

describe("Home past rounds", () => {
  it("lists the kept records, at most a few, each linking to its record page", async () => {
    const asked: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      asked.push(url);
      if (url.startsWith("/api/records/")) {
        return json([{ record: 41, round_number: 812, wargame: "w1", problem: null, problem_title: "p", matchup: "pvp", steps: {},
          started: null, ended: "2026-01-01T00:00:00Z", end_reason: "time_up", incomplete: false }]);
      }
      return json([]);
    }));
    render(<Home params={{}} />);
    const open = await screen.findByText(t("records.open"));
    expect(open.closest("a")?.getAttribute("href")).toBe("/records/41");
    expect(screen.getByText("812")).toBeTruthy();
    expect(asked).toContain(`/api/records/?limit=${HOME_PAST_RECORDS}`);
    expect(screen.getByText(t("home.past_all")).closest("a")?.getAttribute("href")).toBe("/records");
  });
});

describe("Records pages", () => {
  it("shows the records fifty at a time and moves between pages by the address", async () => {
    const asked: string[] = [];
    const line = (record: number) => ({ record, round_number: record, wargame: "w1", problem: null, problem_title: "p", matchup: "pvp", steps: {},
      started: null, ended: new Date(Date.UTC(2026, 0, 1) + record * 60_000).toISOString(), end_reason: "time_up", incomplete: false });
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(String(input), "http://localhost");
      asked.push(`${url.pathname}${url.search}`);
      const offset = Number(url.searchParams.get("offset"));
      const limit = Number(url.searchParams.get("limit"));
      return json(Array.from({ length: 120 }, (_, at) => line(120 - at)).slice(offset, offset + limit));
    }));
    history.replaceState(null, "", "/records");
    const page = render(<Records params={{}} />);
    await screen.findByText("120");
    expect(page.container.querySelectorAll("tbody tr")).toHaveLength(RECORDS_PER_PAGE);
    expect(screen.queryByText(t("records.page_previous"))).toBeNull();
    fireEvent.click(screen.getByText(t("records.page_next")));
    await screen.findByText("70");
    expect(location.search).toBe("?page=2");
    fireEvent.click(screen.getByText(t("records.page_next")));
    await screen.findByText("20");
    expect(page.container.querySelectorAll("tbody tr")).toHaveLength(20);
    expect(screen.queryByText(t("records.page_next"))).toBeNull();
    expect(asked).toEqual([`/api/records/?limit=${RECORDS_PER_PAGE + 1}&offset=0`, `/api/records/?limit=${RECORDS_PER_PAGE + 1}&offset=50`,
      `/api/records/?limit=${RECORDS_PER_PAGE + 1}&offset=100`]);
    history.replaceState(null, "", "/");
  });
});

describe("Record page", () => {
  it("says beside the end time that a record was kept before its judge, as a word and not a badge", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json({ record: 41, round_number: 812, wargame: "w1", problem: null, problem_title: "p", matchup: "pvp", steps: {},
      started: null, ended: "2026-01-01T00:00:00Z", end_reason: "time_up", incomplete: true, score: null })));
    const page = render(<RecordPage params={{ record: "41" }} />);
    await screen.findByText(t("records.incomplete"));
    expect(page.container.querySelector(".hero-title")?.textContent).toBe("p");
    expect(page.container.querySelector(".hero .badge")).toBeNull();
  });

  it("shows the kept score with the result page's tables, the detection mark included", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json({ record: 42, round_number: 813, wargame: "w1", problem: null, problem_title: "p", matchup: "pvp", steps: {},
      started: null, ended: "2026-01-01T00:00:00Z", end_reason: "time_up", incomplete: false, score: { ...score, pending: false } })));
    const page = render(<RecordPage params={{ record: "42" }} />);
    expect(await screen.findByText("Accounts, partial")).toBeTruthy();
    expect(screen.getByRole("columnheader", { name: t("result.detected") })).toBeTruthy();
    expect(page.container.querySelectorAll(".page-body table").length).toBeGreaterThan(0);
  });
});

describe("Record page of a round whose opponent Agent stopped", () => {
  it("says the opponent Agent stopped and shows no taken or detected marks", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json({ record: 43, round_number: 2007, wargame: "w1", problem: null, problem_title: "p", matchup: "def_vs_bot", steps: {},
      started: null, ended: "2026-01-01T00:00:00Z", end_reason: "bot_failed", incomplete: false, score: { ...score, pending: false } })));
    const page = render(<RecordPage params={{ record: "43" }} />);
    expect(await screen.findByText(t("result.bot_failed"))).toBeTruthy();
    expect(screen.queryByText("Accounts, partial")).toBeNull();
    expect(page.container.querySelectorAll(".page-body table")).toHaveLength(0);
  });
});

describe("RoundLobby slot", () => {
  it("names the range slot by its number to staff, never by the stack name", async () => {
    allocationAnswering(67, null);
    const page = render(
      <SessionContext.Provider value={{ me: { user: "admin", approved: true, is_staff: true, must_change_password: false }, loading: false, reload: () => undefined, signedIn: () => undefined }}>
        <RoundLobby params={{ allocation: "67" }} />
      </SessionContext.Provider>,
    );
    expect(await screen.findByText(t("slot.name", { slot: 1 }))).toBeTruthy();
    expect(page.container.textContent).not.toContain("cr-slot");
  });

  it("shows a learner no slot number", async () => {
    allocationAnswering(68, null);
    const page = render(
      <SessionContext.Provider value={{ me: { user: "learner-one", approved: true, is_staff: false, must_change_password: false }, loading: false, reload: () => undefined, signedIn: () => undefined }}>
        <RoundLobby params={{ allocation: "68" }} />
      </SessionContext.Provider>,
    );
    await screen.findByText(t("lobby.create"));
    expect(page.container.textContent).not.toContain(t("slot.name", { slot: 1 }));
  });
});

function roundAnswering(round: number, phases: string[]) {
  const asked: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    asked.push(url);
    if (url.includes("/events/")) return json({ events: [], next: 0 });
    if (url.endsWith(`/api/rounds/${round}/`)) {
      const phase = phases.length > 1 ? phases.shift() : phases[0];
      return json({ round, wargame: "w1", problem: null, matchup: "pvp", phase, allocation: null, ends_at: null, ended: null, end_reason: "", players: [] });
    }
    if (url.includes("/defence/alerts/")) return json({ alerts: [], next: 0, more: false, total: 0 });
    if (url.includes("/defence/traffic/")) return json({ by_origin: [], next: "" });
    if (url.includes("/defence/state/")) return json({ phase: phases[0], matchup: "pvp", objectives: [] });
    return json([]);
  }));
  return asked;
}

describe("RoundHeader before the round runs", () => {
  it("shows nothing but the opponent while waiting and while the range is prepared", async () => {
    const asked = roundAnswering(91, ["created", "starting"]);
    const page = render(<RoundHeader round={91} side="defence" />);
    await settle();
    await settle();
    expect(page.container.querySelector(".roundbar-meta")?.textContent ?? "").toBe("");
    const roundReads = () => asked.filter((url) => url.endsWith("/api/rounds/91/")).length;
    sendToRound(91, { id: 1, kind: "round.starting", at: new Date().toISOString(), body: { started: new Date().toISOString() } });
    await vi.waitFor(() => expect(roundReads()).toBeGreaterThan(1));
    await settle();
    expect(page.container.querySelector(".roundbar-meta")?.textContent ?? "").toBe("");
    expect(screen.queryByText(t("phase.starting"))).toBeNull();
  });

  it("holds only the opponent, the remaining time and the forfeit in the attack header's last minute", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url.endsWith("/api/rounds/97/")) {
        return json({
          round: 97, wargame: "w1", problem: null, matchup: "pvp", phase: "running", allocation: null, started: new Date(Date.now() - 600_000).toISOString(),
          ends_at: new Date(Date.now() + 30_000).toISOString(), ended: null, end_reason: "",
          players: [{ side: "defence", client: "human", username: "learner-one", bot_name: "", step: "", bot_run: null }],
        });
      }
      if (url.includes("/attack/state/")) return json({ phase: "running", remaining: { left: 3, total: 5, origin: null, spent: [] }, objectives: [] });
      return json([]);
    }));
    const page = render(<RoundHeader round={97} side="attack" />);
    await screen.findByText(/^00:\d\d$/);
    const facts = [...page.container.querySelectorAll(".roundbar-fact")].map((fact) => fact.firstElementChild?.textContent ?? "");
    expect(facts).toEqual([t("round.opponent"), t("round.time_left")]);
    expect(page.container.querySelectorAll(".roundbar-actions button")).toHaveLength(1);
  });

  it("gives the player who opened the range the start button in the console", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url.endsWith("/api/rounds/93/")) return json({ round: 93, wargame: "w1", problem: null, matchup: "pvp", phase: "created", operated: true, allocation: 5, ends_at: null, ended: null, end_reason: "", players: [] });
      return json([]);
    }));
    render(<RoundHeader round={93} side="defence" />);
    expect(await screen.findByRole("button", { name: t("lobby.start") })).toBeTruthy();
  });
});

describe("RoundHeader remaining time", () => {
  const SERVER_AHEAD_MS = 40_000;
  const LIMIT_MS = 15 * 60_000;

  function clockAnswering(round: number, phases: string[], localNow: () => number) {
    let endsAt: string | null = null;
    let startedAt: string | null = null;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      const serverAt = localNow() + SERVER_AHEAD_MS;
      const headers = { "Content-Type": "application/json", Date: new Date(serverAt).toUTCString() };
      const answer = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers });
      if (url.includes("/events/")) return answer({ events: [], next: 0 });
      if (url.endsWith(`/api/rounds/${round}/`)) {
        const phase = phases.length > 1 ? phases.shift() : phases[0];
        if (phase === "running" && endsAt === null) {
          startedAt = new Date(serverAt).toISOString();
          endsAt = new Date(serverAt + LIMIT_MS).toISOString();
        }
        return answer({ round, wargame: "w1", problem: null, matchup: "pvp", phase, allocation: null, started: startedAt, ends_at: phase === "running" ? endsAt : null, ended: null, end_reason: "", players: [] });
      }
      return answer([]);
    }));
  }

  function shownMinutesLeft(): number {
    const shown = screen.getByText(/^\d\d:\d\d$/).textContent ?? "";
    const [minutes, seconds] = shown.split(":").map(Number);
    return (minutes ?? 0) * 60 + (seconds ?? 0);
  }

  afterEach(() => {
    forgetServerClock();
    vi.restoreAllMocks();
  });

  it("counts down from the server's clock, not the browser's", async () => {
    forgetServerClock();
    clockAnswering(95, ["running"], () => Date.now());
    render(<RoundHeader round={95} side="attack" />);
    await screen.findByText(/^\d\d:\d\d$/);
    expect(shownMinutesLeft()).toBeLessThanOrEqual(LIMIT_MS / 1000);
    expect(shownMinutesLeft()).toBeGreaterThanOrEqual(LIMIT_MS / 1000 - 2);
  });

  it("paints the full limit at the start when the console was opened long before it", async () => {
    forgetServerClock();
    const openedAt = Date.now();
    let localNow = openedAt;
    vi.spyOn(Date, "now").mockImplementation(() => localNow);
    clockAnswering(96, ["created", "running"], () => localNow);
    render(<RoundHeader round={96} side="defence" />);
    await settle();
    localNow = openedAt + 45_000;
    sendToRound(96, { id: 1, kind: "round.started", at: new Date(localNow).toISOString(), body: { ends_at: null } });
    await screen.findByText(/^\d\d:\d\d$/);
    expect(shownMinutesLeft()).toBeLessThanOrEqual(LIMIT_MS / 1000);
  });
});

describe("defence console", () => {
  it("opens on Kibana, has no alerts tab of its own and never reads the platform's alert list", async () => {
    history.replaceState(null, "", "/rounds/92/defence");
    const asked = roundAnswering(92, ["running"]);
    render(<RoundDefence params={{ round: "92" }} />);
    await vi.waitFor(() => expect(asked.some((url) => url.includes("/defence/kibana/"))).toBe(true));
    await settle();
    expect(screen.queryByRole("tab", { name: "알림" })).toBeNull();
    expect(asked.some((url) => url.includes("/defence/alerts/"))).toBe(false);
    history.replaceState(null, "", "/");
  });
});

describe("signup field errors", () => {
  it("drops a field's server error once that field is changed, and keeps the others", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ errors: [
      { path: "username", code: "username_taken" }, { path: "email", code: "invalid" },
    ] }), { status: 400, headers: { "Content-Type": "application/json" } })));
    const page = render(<Signup params={{}} />);
    await vi.waitFor(() => expect((page.container.querySelector("button[type=submit]") as HTMLButtonElement).disabled).toBe(false));
    fireEvent.input(page.container.querySelector("input[name=email]") as HTMLInputElement, { target: { value: "a@example.com" } });
    fireEvent.input(page.container.querySelector("input[name=username]") as HTMLInputElement, { target: { value: "taken" } });
    fireEvent.input(page.container.querySelector("input[name=password]") as HTMLInputElement, { target: { value: "long-enough-pass" } });
    fireEvent.submit(page.container.querySelector("form") as HTMLFormElement);
    await vi.waitFor(() => expect(page.container.textContent).toContain(t("error.username_taken")));
    fireEvent.input(page.container.querySelector("input[name=username]") as HTMLInputElement, { target: { value: "taken2" } });
    expect(page.container.textContent).not.toContain(t("error.username_taken"));
    expect(page.container.textContent).toContain(tFor("error", "invalid"));
  });
});

describe("signup with Turnstile", () => {
  it("renders the widget with the site key the API gives and sends its token with the sign-up", async () => {
    const sent: unknown[] = [];
    const rendered: Record<string, unknown>[] = [];
    window.turnstile = {
      render: (_where, options) => {
        rendered.push(options);
        (options.callback as (token: string) => void)("token-placeholder");
        return "widget-1";
      },
      reset: () => undefined,
      remove: () => undefined,
    };
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (init?.method === "POST") {
        sent.push(JSON.parse(String(init.body)));
        return new Response(JSON.stringify({ user: "newcomer", approved: false }), { status: 201, headers: { "Content-Type": "application/json" } });
      }
      return new Response(JSON.stringify({ turnstile_site_key: "site-placeholder" }), { status: 200, headers: { "Content-Type": "application/json" } });
    }));
    const page = render(<Signup params={{}} />);
    await vi.waitFor(() => expect(rendered).toHaveLength(1));
    expect(rendered[0]).toMatchObject({ sitekey: "site-placeholder", action: "signup" });
    fireEvent.input(page.container.querySelector("input[name=email]") as HTMLInputElement, { target: { value: "a@example.com" } });
    fireEvent.input(page.container.querySelector("input[name=username]") as HTMLInputElement, { target: { value: "newcomer" } });
    fireEvent.input(page.container.querySelector("input[name=password]") as HTMLInputElement, { target: { value: "long-enough-pass" } });
    fireEvent.submit(page.container.querySelector("form") as HTMLFormElement);
    await vi.waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toMatchObject({ username: "newcomer", turnstile: "token-placeholder" });
    delete window.turnstile;
  });

  it("keeps the sign-up button off while the check has given no token", async () => {
    const sent: unknown[] = [];
    let answer: ((token: string) => void) | null = null;
    window.turnstile = {
      render: (_where, options) => {
        answer = options.callback as (token: string) => void;
        return "widget-1";
      },
      reset: () => undefined,
      remove: () => undefined,
    };
    vi.stubGlobal("fetch", vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      if (init?.method === "POST") sent.push(JSON.parse(String(init.body)));
      return new Response(JSON.stringify({ turnstile_site_key: "site-placeholder" }), { status: 200, headers: { "Content-Type": "application/json" } });
    }));
    const page = render(<Signup params={{}} />);
    const button = page.container.querySelector("button[type=submit]") as HTMLButtonElement;
    await vi.waitFor(() => expect(answer).not.toBeNull());
    expect(button.disabled).toBe(true);
    fireEvent.submit(page.container.querySelector("form") as HTMLFormElement);
    expect(sent).toHaveLength(0);
    answer!("token-placeholder");
    await vi.waitFor(() => expect(button.disabled).toBe(false));
    answer!("");
    await vi.waitFor(() => expect(button.disabled).toBe(true));
    delete window.turnstile;
  });

  it("shows no widget and loads no script while the API gives no site key", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ turnstile_site_key: "" }),
      { status: 200, headers: { "Content-Type": "application/json" } })));
    const page = render(<Signup params={{}} />);
    await settle();
    expect(page.container.querySelector(".turnstile")).toBeNull();
    expect(document.querySelector("script[src*='challenges.cloudflare.com']")).toBeNull();
  });
});

describe("sign-in with Turnstile after repeated failures", () => {
  const SIGNED_IN = { user: "operator", is_staff: true, must_change_password: false, approved: true };
  const answer = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
  const required = { errors: [{ path: "turnstile", code: "turnstile_required" }] };

  function typeCredentials(page: ReturnType<typeof render>) {
    fireEvent.input(page.container.querySelector("input[name=username]") as HTMLInputElement, { target: { value: "operator" } });
    fireEvent.input(page.container.querySelector("input[name=password]") as HTMLInputElement, { target: { value: "long-enough-pass" } });
    fireEvent.submit(page.container.querySelector("form") as HTMLFormElement);
  }

  it("shows no widget and reads no site key while the API asks for no check", async () => {
    const asked: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      asked.push(`${init?.method ?? "GET"} ${String(input)}`);
      if (init?.method === "POST") return answer(401, { errors: [{ path: "", code: "wrong_credentials" }] });
      return answer(200, { ok: true });
    }));
    const page = render(<Login params={{}} />);
    typeCredentials(page);
    await vi.waitFor(() => expect(page.container.textContent).toContain(t("error.wrong_credentials")));
    expect(page.container.querySelector(".turnstile")).toBeNull();
    expect(asked.some((one) => one.includes("/api/auth/signup/"))).toBe(false);
  });

  it("on turnstile_required shows the widget with the sign-in action and resends the sign-in with its token", async () => {
    const sent: Record<string, unknown>[] = [];
    const rendered: Record<string, unknown>[] = [];
    window.turnstile = {
      render: (_where, options) => {
        rendered.push(options);
        (options.callback as (token: string) => void)("token-placeholder");
        return "widget-1";
      },
      reset: () => undefined,
      remove: () => undefined,
    };
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (init?.method === "POST") {
        sent.push(JSON.parse(String(init.body)));
        return sent.length === 1 ? answer(400, required) : answer(200, SIGNED_IN);
      }
      if (String(input).includes("/api/auth/signup/")) return answer(200, { turnstile_site_key: "site-placeholder" });
      return answer(200, { ok: true });
    }));
    const signedIn = vi.fn();
    const page = render(
      <SessionContext.Provider value={{ me: undefined, loading: false, reload: () => undefined, signedIn }}>
        <Login params={{}} />
      </SessionContext.Provider>,
    );
    typeCredentials(page);
    await vi.waitFor(() => expect(sent).toHaveLength(2));
    expect(sent[0]).toEqual({ username: "operator", password: "long-enough-pass", turnstile: "" });
    expect(rendered[0]).toMatchObject({ sitekey: "site-placeholder", action: "signin" });
    expect(sent[1]).toEqual({ username: "operator", password: "long-enough-pass", turnstile: "token-placeholder" });
    await vi.waitFor(() => expect(signedIn).toHaveBeenCalledWith(SIGNED_IN));
    delete window.turnstile;
  });

  it("says why it asks and keeps the button off until the check gives a token", async () => {
    const sent: unknown[] = [];
    window.turnstile = { render: () => "widget-1", reset: () => undefined, remove: () => undefined };
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (init?.method === "POST") {
        sent.push(JSON.parse(String(init.body)));
        return answer(400, required);
      }
      if (String(input).includes("/api/auth/signup/")) return answer(200, { turnstile_site_key: "site-placeholder" });
      return answer(200, { ok: true });
    }));
    const page = render(<Login params={{}} />);
    typeCredentials(page);
    await vi.waitFor(() => expect(page.container.querySelector(".turnstile")).not.toBeNull());
    expect(page.container.textContent).toContain(t("error.turnstile_required"));
    const button = page.container.querySelector("button[type=submit]") as HTMLButtonElement;
    await vi.waitFor(() => expect(button.disabled).toBe(true));
    fireEvent.submit(page.container.querySelector("form") as HTMLFormElement);
    expect(sent).toHaveLength(1);
    delete window.turnstile;
  });
});

describe("padded card head", () => {
  it("pulls a card head inside a padded card out to the card's edges, with room under it", () => {
    const css = readFileSync("src/theme/components.css", "utf-8");
    const pad = /\.card-pad \{ padding: (\d+)px; \}/.exec(css)?.[1];
    expect(css).toContain(`.card-pad > .card-head { margin: -${pad}px -${pad}px 16px; }`);
  });
});

describe("home design the user had back on 2026-12-03", () => {
  it("names the product in the top bar with its brand mark", () => {
    const bar = render(<TopNav brand="CR" home="/" />);
    expect(bar.container.querySelector(".topnav-brand svg")).not.toBeNull();
  });
});

describe("no phone-only layout", () => {
  it("draws a table the same at every width and keeps no phone-only rule for tables, the rail or the top navigation", () => {
    const page = render(<Table rows={[{ at: "07:14", red: "attack", blue: null }]} rowKey={(row) => row.at} columns={[
      { key: "at", label: "at", cell: (row) => row.at },
      { key: "red", label: "red", cell: (row) => row.red },
      { key: "blue", label: "blue", cell: (row) => row.blue },
    ]} />);
    expect(page.container.querySelector("table")?.className).toBe("table");
    expect(page.container.querySelector("td[data-label], td.is-blank")).toBeNull();
    const css = readFileSync("src/theme/components.css", "utf-8");
    expect(css).not.toMatch(/table-stack|\.rail-btn \{ flex: 1 0 54px|topnav-links \{ flex-basis: 100%/);
  });
});

describe("text picked by who reads it", () => {
  const problem = (id: number, matchups: string[]) => ({ id, wargame: "w1", side: "defence", title: `p${id}`, summary: "", matchups, bot_steps: ["1"] });

  it("offers every bot problem to every approved learner", () => {
    const listed = [problem(1, ["def_vs_bot"]), problem(2, ["atk_vs_bot"]), problem(3, ["pvp"])];
    expect(botRoundProblems(listed).map((one) => one.id)).toEqual([1, 2]);
  });

  it("names who ended the round beside the end reason: the staff member or the learner who opened the range", () => {
    expect(endReasonText({ end_reason: "ended_by_operator", ended_by: "admin", ended_by_role: "staff" })).toBe("관리자 admin 님이 중간에 끝냄");
    expect(endReasonText({ end_reason: "ended_by_operator", ended_by: "pvp", ended_by_role: "opener" })).toBe("pvp 님이 중간에 끝냄");
    expect(endReasonText({ end_reason: "time_limit", ended_by: "", ended_by_role: "" })).toBe(t("end_reason.time_limit"));
    expect(endedByText({ end_reason: "ended_by_operator", ended_by: "admin", ended_by_role: "staff" })).toBe("관리자 admin 님이 중간에 끝냄");
  });

  it("shows the result from the seat the reader played, and no side to a reader who played none", () => {
    const shown = { players: [{ side: "attack", client: "human", username: "red" }, { side: "defence", client: "human", username: "blue" }] } as never;
    expect(viewerSide(null, shown, "red")).toBe("attack");
    expect(viewerSide(null, shown, "blue")).toBe("defence");
    expect(viewerSide(null, shown, "staff")).toBeUndefined();
    expect(viewerSide("attack", shown, "blue")).toBe("attack");
  });

  it("says why a loot submission took no new objective: no account of this round matched, or only objectives already taken", () => {
    expect(noNewObjective({ at: "", lost: false, objectives: [], matched: 0 })).toContain("라운드마다");
    expect(noNewObjective({ at: "", lost: false, objectives: [], matched: 2 })).toContain("계정 2개");
  });
});

describe("Records order", () => {
  it("lists the latest end first and a record with no end last", () => {
    const line = (record: number, ended: string | null) => ({ record, ended }) as never;
    const ordered = byEndDescending([line(1, "2026-12-01T10:00:00Z"), line(2, null), line(3, "2026-12-02T10:00:00Z")]);
    expect(ordered.map((one: { record: number }) => one.record)).toEqual([3, 1, 2]);
  });
});

describe("home lists", () => {
  it("lists past records latest round first, as the round list does", () => {
    const record = (round_number: number, ended: string) => ({ record: round_number, round_number, ended }) as never;
    expect(latestFirst([record(3, "2026-01-01T00:05:00Z"), record(5, "2026-01-01T00:04:00Z"), record(4, "2026-01-01T00:06:00Z")]).map((one: { round_number: number }) => one.round_number)).toEqual([5, 4, 3]);
  });
});

describe("r25 range page and polling", () => {
  const created = { round: 70, wargame: "w1", problem: null, problem_title: null, matchup: "pvp", phase: "created", ending: false,
    players: [{ side: "attack", client: "human", username: "red-one", bot_name: null, step: null, bot_run: null }, { side: "defence", client: "human", username: null, bot_name: null, step: null, bot_run: null }] };

  it("hides the create form while a round is not finished, offers the open seat and discards a round that never started", async () => {
    history.replaceState(null, "", "/allocations/66");
    const calls: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (init?.method && init.method !== "GET") calls.push(`${init.method} ${url}`);
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url.endsWith("/heartbeat/")) return json({ expires_at: "2026-01-01T00:30:00Z" });
      if (url.endsWith("/discard/")) return new Response(null, { status: 204 });
      if (url.startsWith("/api/problems/") || url.startsWith("/api/bot-steps/") || url.startsWith("/api/accounts/")) return json([]);
      return json({ allocation: 66, wargame: "w1", slot: 1, ready: true, objective_fallen: false, opened: "2026-01-01T00:00:00Z", closed_reason: "", expires_at: "2026-01-01T00:30:00Z", closed: null, rounds: [created] });
    }));
    render(<RoundLobby params={{ allocation: "66" }} />);
    expect(await screen.findByText(t("home.join_side", { side: tFor("side", "defence"), ro: "로" }))).toBeTruthy();
    expect(screen.queryByText(t("lobby.create_submit"))).toBeNull();
    expect(screen.queryByText(t("error.round_open"))).toBeNull();
    expect(screen.getByText(t("home.join_side", { side: tFor("side", "defence"), ro: "로" }))).toBeTruthy();
    fireEvent.click(screen.getByText(t("lobby.discard")));
    expect(screen.getByText(t("common.cancel"))).toBeTruthy();
    fireEvent.click(screen.getByText(t("lobby.discard_confirm")));
    await vi.waitFor(() => expect(calls).toContain("POST /api/rounds/70/discard/"));
    history.replaceState(null, "", "/");
  });

  it("keeps the result page's header while the round still runs, without the next round", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/events/")) return json({ events: [], next: 0, judged: false });
      if (url.includes("/score/")) return json({ ...score, pending: true });
      return json({ round: 95, allocation: 9, wargame: "w1", problem: null, matchup: "pvp", phase: "running", ending: false, players: [],
        started: null, ends_at: null, ended: null, end_reason: "", operated: false });
    }));
    const page = render(<Result params={{ round: "95" }} />);
    expect(await screen.findByText(t("round.name", { round: 95 }))).toBeTruthy();
    expect(page.container.querySelector(".hero")).not.toBeNull();
  });

  it("closes the round's event stream for good once the platform says the round is settled", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url.includes("/score/")) return json({ ...score, pending: false });
      return json({ round: 93, allocation: 9, wargame: "w1", problem: null, matchup: "pvp", phase: "ended", ending: false, players: [],
        started: null, ends_at: null, ended: null, end_reason: "time_up", operated: false });
    }));
    vi.useFakeTimers();
    render(<Result params={{ round: "93" }} />);
    await vi.advanceTimersByTimeAsync(10);
    FakeEventSource.live(93)!.state(12, true);
    await vi.advanceTimersByTimeAsync(60_000);
    expect(FakeEventSource.of(93).length).toBeGreaterThan(0);
    expect(FakeEventSource.of(93).every((one) => one.closed)).toBe(true);
    vi.useRealTimers();
  });
});

describe("r26 range page", () => {
  const learner = { user: "learner-one", approved: true, is_staff: false, must_change_password: false };
  const seat = (side: string, username: string | null) => ({ side, client: "human", username, bot_name: null, step: null, bot_run: null });
  function answering(allocation: Record<string, unknown>) {
    const reads: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url.endsWith("/heartbeat/")) return json({ expires_at: "2026-01-01T00:30:00Z" });
      if (url.startsWith("/api/problems/") || url.startsWith("/api/bot-steps/") || url.startsWith("/api/accounts/")) return json([]);
      reads.push(url);
      return json({ allocation: 70, wargame: "w1", slot: 1, ready: true, objective_fallen: false, opened: "2026-01-01T00:00:00Z", closed_reason: "", expires_at: "2026-01-01T00:30:00Z", closed: null, rounds: [], ...allocation });
    }));
    return reads;
  }
  const inSession = (node: preact.ComponentChild) => <SessionContext.Provider value={{ me: learner, loading: false, reload: () => undefined, signedIn: () => undefined }}>{node}</SessionContext.Provider>;

  it("says the attacker already reached an objective only once the round has ended", async () => {
    answering({ objective_fallen: true, rounds: [{ round: 80, wargame: "w1", problem: null, problem_title: null, matchup: "pvp", phase: "running", players: [seat("attack", "red"), seat("defence", "learner-one")] }] });
    const page = render(inSession(<RoundLobby params={{ allocation: "70" }} />));
    await screen.findByText("80");
    expect(page.container.textContent).not.toContain(t("error.objective_fallen"));
    cleanup();
    answering({ objective_fallen: true, rounds: [{ round: 80, wargame: "w1", problem: null, problem_title: null, matchup: "pvp", phase: "ended", players: [seat("attack", "red"), seat("defence", "learner-one")] }] });
    const ended = render(inSession(<RoundLobby params={{ allocation: "70" }} />));
    await screen.findByText(t("round.see_result"));
    expect(await screen.findByText(t("error.objective_fallen"))).toBeTruthy();
    expect(ended.container.textContent?.split(t("error.objective_fallen")).length).toBe(2);
  });

  it("lists the wargame's objectives on the 1:1 create form", async () => {
    answering({ objectives: [{ key: "board-auth-user-admin", name: "Admin account" }] });
    render(inSession(<RoundLobby params={{ allocation: "70" }} />));
    expect(await screen.findByText("Admin account")).toBeTruthy();
    expect(screen.getByText(t("lobby.objectives"))).toBeTruthy();
  });

  it("reads the range again when the stream says a running round's bot was picked up, and not on a timer", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const reads = answering({ rounds: [{ round: 81, wargame: "w1", problem: 1, problem_title: "P", matchup: "atk_vs_bot", phase: "running",
        players: [seat("attack", "learner-one"), { side: "defence", client: "bot", username: null, bot_name: "b", step: "1", bot_run: "queued" }] }] });
      render(inSession(<RoundLobby params={{ allocation: "70" }} />));
      await screen.findByText("81");
      await vi.waitFor(() => expect(FakeEventSource.live(81)).toBeDefined());
      const before = reads.length;
      await vi.advanceTimersByTimeAsync(10_000);
      expect(reads.length).toBe(before);
      sendToRound(81, { id: 4, kind: "player.bot_run", at: new Date().toISOString(), body: { side: "defence", status: "running" } });
      await vi.waitFor(() => expect(reads.length).toBeGreaterThan(before));
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("r26 home tiles", () => {
  it("shows a problem tile its title and matchup only, with no summary or side badge repeating them", () => {
    const problem = { id: 5, wargame: "w1", side: "attack", title: "Take the accounts", summary: "Take the accounts before the bot blocks you", matchups: ["atk_vs_bot"], bot_steps: ["1"] };
    const page = render(<ProblemTiles catalogue={{ wargames: [{ wargame: "w1", rounds: [problem] }] } as never} />);
    expect(page.container.textContent).toContain("Take the accounts");
    expect(page.container.textContent).not.toContain(problem.summary);
    expect(page.container.querySelectorAll(".tile-foot .badge").length).toBe(0);
  });
});

describe("staff records players", () => {
  it("reads each side's player from the record line, blank when a bot or nobody played", () => {
    const line = { attack_player: null, defence_player: "learner-two" } as unknown as Parameters<typeof playerOf>[0];
    expect(playerOf(line, "defence")).toBe("learner-two");
    expect(playerOf(line, "attack")).toBe("");
  });
});

describe("r32 home", () => {
  it("points a range refusal at the range the learner holds", () => {
    expect(heldRangeOf(new ApiError(409, [{ path: "", code: "range_held", params: { allocation: 957 } }]))).toBe(957);
    expect(heldRangeOf(new ApiError(409, [{ path: "", code: "range_unavailable" }]))).toBeNull();
    expect(heldRangeLine({ allocation: 957, wargame: "w1", slot: 1, ready: true, objective_fallen: false, opened: "2026-01-01T00:00:00Z", closed_reason: "", expires_at: "", closed: null, ended_rounds: 0, rounds: [{ round: 12, wargame: "w1", problem: null, problem_title: null, matchup: "pvp", phase: "running", ending: false, starting_since: null, players: [] }] }))
      .toBe("");
  });
});

describe("result page while its reads are out", () => {
  it("shows the loading line at once and no empty slot above the tables once judged", async () => {
    let answerRound: (value: Response) => void = () => undefined;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url === "/api/rounds/98/") return new Promise<Response>((resolve) => { answerRound = resolve; });
      if (url.startsWith("/api/rounds/98/score/")) return json({ ...score, pending: false });
      return json([]);
    }));
    history.replaceState(null, "", "/rounds/98/result?side=attack");
    const page = render(<Result params={{ round: "98" }} />);
    expect(await screen.findByText(t("common.loading"))).toBeTruthy();
    answerRound(json({ round: 98, allocation: null, wargame: "w1", problem: null, matchup: "pvp", phase: "ended", ending: false, players: [],
      started: null, ends_at: null, ended: "2026-01-01T00:10:00Z", end_reason: "forfeit_attack", operated: false }));
    await vi.waitFor(() => expect(screen.queryByText(t("common.loading"))).toBeNull());
    expect(page.container.querySelector(".is-reserved")).toBeNull();
    history.replaceState(null, "", "/");
  });
  it("draws the objectives from the round and side state while the score read after a forfeit is still out", async () => {
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/events/")) return Promise.resolve(json({ events: [], next: 0 }));
      if (url.startsWith("/api/rounds/99/score/")) return new Promise<Response>(() => undefined);
      if (url === "/api/rounds/99/attack/state/") return Promise.resolve(json({ round: 99, phase: "ended", objectives: [{ key: "admin", name: "Admin account", state: "lost" }, { key: "posts", name: "Posts", state: "kept" }], origins: [], remaining: { origin: null, left: 0, total: 0, spent: [] } }));
      if (url === "/api/rounds/99/") return Promise.resolve(json({ round: 99, allocation: null, wargame: "w1", problem: null, matchup: "pvp", phase: "ended", ending: false, players: [],
        started: null, ends_at: null, ended: "2026-01-01T00:10:00Z", end_reason: "forfeit_attack", operated: false }));
      return Promise.resolve(json([]));
    }));
    history.replaceState(null, "", "/rounds/99/result?side=attack");
    render(<Result params={{ round: "99" }} />);
    expect(await screen.findByText("Admin account")).toBeTruthy();
    expect(screen.queryByText(t("common.loading"))).toBeNull();
    history.replaceState(null, "", "/");
  });
});
