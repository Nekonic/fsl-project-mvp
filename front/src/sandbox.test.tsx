import { cleanup, fireEvent, render, screen } from "@testing-library/preact";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { SessionContext } from "./api/hooks";
import { RoundHeader } from "./console/RoundHeader";
import { RoundLobby, seatsOfUser } from "./pages/RoundLobby";
import { playsTheWargame } from "./pages/roundText";
import { t, tFor } from "./strings";

const ME = "learner-one";
const SEATS = [
  { side: "attack", client: "human", username: ME, bot_name: "", step: "", bot_run: null, left_of_round_s: null },
  { side: "defence", client: "human", username: ME, bot_name: "", step: "", bot_run: null, left_of_round_s: null },
];

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function signedIn(children: preact.ComponentChildren) {
  return (
    <SessionContext.Provider value={{ me: { user: ME, approved: true, is_staff: false, must_change_password: false }, loading: false, reload: () => undefined, signedIn: () => undefined }}>
      {children}
    </SessionContext.Provider>
  );
}

function rangeAnswering(rounds: unknown[], posted: unknown[] = []) {
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url.includes("/events/")) return json({ events: [], next: 0 });
    if (url.endsWith("/heartbeat/")) return json({ expires_at: "2026-01-01T00:30:00Z" });
    if (url.endsWith("/rounds/") && init?.method === "POST") {
      posted.push(JSON.parse(String(init.body)));
      return json({ round: 90, players: SEATS, bot_tokens: {} }, 201);
    }
    if (url === "/api/wargames/") return json([{ id: "w1", name: "First wargame", lead: "Django", about: "A forum", host: "w1.range.fsl.aps.or.kr" }]);
    if (url.startsWith("/api/problems/") || url.startsWith("/api/bot-steps/") || url.startsWith("/api/accounts/")) return json([]);
    if (url.startsWith("/api/rounds/")) return json({ round: 90, wargame: "w1", allocation: 70, operated: true, matchup: "sandbox", phase: "created", players: SEATS, ends_at: null, started: null, ending: false, end_reason: "" });
    return json({ allocation: 70, wargame: "w1", slot: 1, ready: true, expires_at: "2026-01-01T00:30:00Z", closed: null, rounds });
  }));
}

beforeEach(() => {
  document.cookie = "cr_csrf=token";
  vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  history.replaceState(null, "", "/");
});

describe("sandbox matchup", () => {
  it("is named sandbox and plays the wargame like 1:1", () => {
    expect(tFor("matchup", "sandbox")).toBe("sandbox");
    expect([playsTheWargame("sandbox"), playsTheWargame("pvp"), playsTheWargame("def_vs_bot")]).toEqual([true, true, false]);
  });

  it("seats the learner in both seat cards on the range page and sends both seats under their name", async () => {
    history.replaceState(null, "", "/allocations/70?matchup=sandbox");
    const posted: unknown[] = [];
    rangeAnswering([], posted);
    render(signedIn(<RoundLobby params={{ allocation: "70" }} />));

    const chosen = await screen.findByLabelText(tFor("matchup", "sandbox"));
    expect((chosen as HTMLInputElement).checked).toBe(true);
    expect(screen.getAllByText(ME).length).toBe(2);
    expect(document.querySelector('input[name="player-attack"]')).toBeNull();
    expect(await screen.findByText(t("pane.brief_pvp"))).toBeTruthy();
    const submit = (await screen.findByText(t("lobby.create_submit"))).closest("button");
    await vi.waitFor(() => expect(submit?.disabled).toBe(false));
    submit?.click();
    await vi.waitFor(() => expect(posted).toEqual([{ matchup: "sandbox", players: { attack: { username: ME }, defence: { username: ME } } }]));
  });

  it("offers sandbox next to 1:1 and switches the seat cards when picked", async () => {
    history.replaceState(null, "", "/allocations/70");
    rangeAnswering([]);
    render(signedIn(<RoundLobby params={{ allocation: "70" }} />));

    fireEvent.click(await screen.findByLabelText(tFor("matchup", "sandbox")));

    await vi.waitFor(() => expect(screen.getAllByText(ME).length).toBe(2));
    expect(document.querySelector('input[name="player-defence"]')).toBeNull();
  });

  it("lets the learner start a sandbox round at once and open either console from the range page", async () => {
    history.replaceState(null, "", "/allocations/70");
    const line = { round: 90, wargame: "w1", problem: null, problem_title: null, matchup: "sandbox", phase: "created", ending: false, players: SEATS };
    rangeAnswering([line]);
    render(signedIn(<RoundLobby params={{ allocation: "70" }} />));

    const start = await screen.findByRole("button", { name: t("lobby.start") });
    expect((start as HTMLButtonElement).disabled).toBe(false);
    expect(screen.getByText(t("page.attack")).closest("a")?.getAttribute("href")).toBe("/rounds/90/attack");
    expect(screen.getByText(t("page.defence")).closest("a")?.getAttribute("href")).toBe("/rounds/90/defence");
    expect(seatsOfUser(line as never, ME)).toEqual(["attack", "defence"]);
  });
});

describe("sandbox console header", () => {
  function roundAnswering() {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/heartbeat/")) return json({ expires_at: "2026-01-01T00:30:00Z" });
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url.endsWith("/defence/state/")) return json({ phase: "running", objectives: [], mistakes: { counted: true, allowed: 3, left: 3, made: [] } });
      if (url.endsWith("/state/")) return json({ phase: "running", objectives: [], origins: [], remaining: { left: 3, total: 3 } });
      if (url.includes("/origins/")) return json({ origins: [] });
      return json({ round: 91, wargame: "w1", allocation: 70, operated: true, matchup: "sandbox", phase: "running", players: SEATS, ends_at: null, started: null, ending: false, end_reason: "" });
    }));
  }

  it.each([["attack", "page.defence", "/rounds/91/defence"], ["defence", "page.attack", "/rounds/91/attack"]] as const)(
    "puts a link to the other console in the %s console's bar instead of naming the learner as their own opponent", async (side, other, href) => {
      roundAnswering();
      render(signedIn(<RoundHeader round={91} side={side} />));

      const link = await screen.findByText(t(other));
      expect(link.closest("a")?.getAttribute("href")).toBe(href);
      expect(screen.queryByText(t("round.opponent"))).toBeNull();
      expect(screen.getByRole("button", { name: t("round.forfeit") })).toBeTruthy();
    });
});
