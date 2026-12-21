import { cleanup, render, waitFor } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { forgetServerClock } from "./api/serverClock";
import { leftHeard } from "./console/RoundHeader";
import { RoundDefence } from "./pages/RoundDefence";
import { forgetRounds } from "./roundMemory";
import { t } from "./strings";
import { FakeEventSource, sendToRound } from "./testing/fakeEventSource";

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  forgetRounds();
  forgetServerClock();
});

const LATER = new Date(Date.now() + 3_600_000).toISOString();
const PLAYERS = [
  { side: "attack", client: "human", username: "red-player", bot_name: "", step: "", bot_run: null, left_of_round_s: null },
  { side: "defence", client: "human", username: "blue-player", bot_name: "", step: "", bot_run: null, left_of_round_s: null },
];

function shownRound(round: number) {
  return {
    round, allocation: 961, wargame: "w1", problem: null, matchup: "pvp", phase: "running", ending: false, players: PLAYERS,
    started: "2026-01-01T00:00:00Z", ends_at: LATER, ended: null, end_reason: "", ended_by: "", ended_by_role: "",
    operated: true, judge_at: null,
  };
}

function defenceState(round: number) {
  return {
    round, matchup: "pvp", phase: "running", started: null, ends_at: null, end_reason: "",
    brief: { title: "First wargame", summary: "", body: "" }, target: { public_url: "https://w1.range.fsl.aps.or.kr/", hosts: ["w1.range.fsl.aps.or.kr"] },
    objectives: [{ key: "a", name: "Objective A", state: "kept", seen: null }],
    ids: { version: 1 }, waf: { version: 1 }, alerts_total: 0,
    mistakes: { counted: true, allowed: 3, left: 3, made: [] },
  };
}

const MISTAKE = { id: 7, kind: "defence.mistake" as const, at: "2026-01-01T00:01:00Z", player_side: "defence" as const, body: { mistake: "customer_denied", engine: "waf", version: 2, count: 1, left: 2 } };

describe("remaining chances after a mistake in the terminal", () => {
  it("takes the count the mistake event carries, before the state read catches up", async () => {
    const round = 3801;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/events/")) return json({ events: [], next: 6 });
      if (url === `/api/rounds/${round}/`) return json(shownRound(round));
      if (url.includes("/defence/state/")) return json(defenceState(round));
      if (url.includes("/versions/")) return json([]);
      return json({ errors: [{ path: "", code: "not_found" }] }, 404);
    }));
    render(<RoundDefence params={{ round: String(round) }} />);

    await waitFor(() => expect(document.querySelector(".roundbar")?.textContent).toContain(t("mistakes.left", { left: 3, allowed: 3 })));
    await waitFor(() => expect(FakeEventSource.live(round)).toBeDefined());
    sendToRound(round, MISTAKE);
    await waitFor(() => expect(document.querySelector(".roundbar")?.textContent).toContain(t("mistakes.left", { left: 2, allowed: 3 })));
  }, 10_000);

  it("forgets the count heard in one round when the page moves to the next", async () => {
    const first = 3802;
    const next = 3803;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      const round = url.includes(`/${first}/`) ? first : next;
      if (url.includes("/events/")) return json({ events: [], next: 6 });
      if (url === `/api/rounds/${round}/`) return json(shownRound(round));
      if (url.includes("/defence/state/")) return json(defenceState(round));
      if (url.includes("/versions/")) return json([]);
      return json({ errors: [{ path: "", code: "not_found" }] }, 404);
    }));
    const shown = render(<RoundDefence params={{ round: String(first) }} />);
    await waitFor(() => expect(FakeEventSource.live(first)).toBeDefined());
    sendToRound(first, { ...MISTAKE, body: { ...MISTAKE.body, count: 2, left: 1 } });
    await waitFor(() => expect(document.querySelector(".roundbar")?.textContent).toContain(t("mistakes.left", { left: 1, allowed: 3 })), { timeout: 6_000 });

    shown.rerender(<RoundDefence params={{ round: String(next) }} />);

    await waitFor(() => expect(document.querySelector(".roundbar")?.textContent).toContain(t("mistakes.left", { left: 3, allowed: 3 })), { timeout: 6_000 });
  }, 15_000);

  it("reads the lowest count among the events heard", () => {
    expect(leftHeard([{ body: { left: 2 } }, { body: { left: 1 } }, { body: {} }])).toBe(1);
    expect(leftHeard([{ body: { left: "2" } }])).toBeUndefined();
  });
});
