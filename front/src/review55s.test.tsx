import { cleanup, render, screen, waitFor } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { t } from "./strings";
import { forgetPressed, notePressed, shownStartingSeconds, StartingFor } from "./console/RoundHeader";
import { follow, FOLLOW_BEFORE_START_EVERY_MS, FOLLOW_EVERY_MS, followUntilStarted } from "./api/follow";
import { forgetServerClock } from "./api/serverClock";
import { ShellFrame } from "./panes/Terminal";
import { Kibana } from "./panes/Kibana";
import { Site } from "./panes/Site";
import { factLines } from "./pages/Debrief";
import { RoundDefence } from "./pages/RoundDefence";
import { rememberRound } from "./roundMemory";
import { PostureList } from "./panes/staff/PostureList";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  forgetServerClock();
});

const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });

describe("the start count (review r55 S1)", () => {
  it("counts from the press and never goes back when the server's later time arrives", () => {
    const round = 5501;
    const pressed = Date.now() - 5_000;
    vi.spyOn(Date, "now").mockReturnValue(pressed);
    notePressed(round);
    vi.mocked(Date.now).mockRestore();
    const now = pressed + 5_200;
    expect(shownStartingSeconds(round, null, now)).toBe(5);
    expect(shownStartingSeconds(round, new Date(pressed + 4_000).toISOString(), now)).toBe(5);
    expect(shownStartingSeconds(round, new Date(pressed + 4_000).toISOString(), now - 3_000)).toBe(5);
    expect(shownStartingSeconds(round, new Date(pressed + 4_000).toISOString(), now + 1_000)).toBe(6);
    forgetPressed(round);
  });

  it("gives the seat that did not press the same seconds from the server's press time", () => {
    const since = new Date(Date.now() - 6_000).toISOString();
    render(<StartingFor round={5502} since={since} />);
    expect(screen.getByText(t("r33.lobby.starting_elapsed", { seconds: 6 }))).toBeTruthy();
    forgetPressed(5502);
  });

  it("reads the round's events every second while the round waits for its start, and every three seconds after", async () => {
    const reads: number[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      if (String(input).includes("/events/")) reads.push(Date.now());
      return json({ events: [], next: 0 });
    }));
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
    const stopFollowing = follow(5503, () => undefined, false, ["round.starting"]);
    const stopWaiting = followUntilStarted(5503);
    await vi.advanceTimersByTimeAsync(0);
    await waitFor(() => expect(reads.length).toBe(1));
    await vi.advanceTimersByTimeAsync(FOLLOW_BEFORE_START_EVERY_MS);
    await waitFor(() => expect(reads.length).toBe(2));
    await vi.advanceTimersByTimeAsync(FOLLOW_BEFORE_START_EVERY_MS);
    await waitFor(() => expect(reads.length).toBe(3));
    stopWaiting();
    await vi.advanceTimersByTimeAsync(FOLLOW_BEFORE_START_EVERY_MS);
    await waitFor(() => expect(reads.length).toBe(4));
    await vi.advanceTimersByTimeAsync(FOLLOW_EVERY_MS - 1);
    expect(reads.length).toBe(4);
    await vi.advanceTimersByTimeAsync(1);
    await waitFor(() => expect(reads.length).toBe(5));
    stopFollowing();
  });
});

describe("the terminal's wait (review r55 S4)", () => {
  it("holds the keys typed while it connects instead of sending them to a shell that is not there yet", async () => {
    render(<ShellFrame src="about:blank" title="waf" />);
    const frame = document.querySelector("iframe") as HTMLIFrameElement;
    await waitFor(() => {
      const typed = new KeyboardEvent("keydown", { key: "c", cancelable: true, bubbles: true });
      frame.contentDocument?.body.dispatchEvent(typed);
      expect(typed.defaultPrevented).toBe(true);
    });
  });

  it("keeps counting one wait when the frame is shown again", async () => {
    const first = render(<ShellFrame src="about:blank#kali" title="kali" />);
    await waitFor(() => expect(screen.getByRole("status").textContent).toBe(t("terminal.connecting", { seconds: 1 })), { timeout: 3_000 });
    first.unmount();
    render(<ShellFrame src="about:blank#kali" title="kali" />);
    expect(screen.getByRole("status").textContent).not.toBe(t("terminal.connecting", { seconds: 0 }));
  });
});

describe("the Kibana pane's wait (review r55 S5)", () => {
  it("counts its seconds from the first read until Kibana has drawn its page", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url.includes("/kibana/")) return json({ space_url: "about:blank#kibana" });
      return json({ phase: "running", ends_at: null, judge_at: null });
    }));
    render(<Kibana round={5505} side="defence" placement="main" />);
    expect(await screen.findByText(/^Kibana 여는 중 \d+초$/)).toBeTruthy();
    const frame = await waitFor(() => {
      const found = document.querySelector("iframe");
      expect(found).not.toBeNull();
      return found as HTMLIFrameElement;
    });
    expect(screen.getByRole("status").textContent).toMatch(/^Kibana 여는 중 \d+초$/);
    await waitFor(() => {
      const page = frame.contentDocument;
      if (page && !page.querySelector(".euiHeader")) page.body.innerHTML = '<header class="euiHeader"></header>';
      expect(screen.queryByRole("status")).toBeNull();
    });
  });
});

describe("the site pane's wait (review r55 S6)", () => {
  it("counts its seconds from the moment it opens, while the target's address is still being read", async () => {
    let answerState: (value: Response) => void = () => undefined;
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/state/")) return new Promise<Response>((resolve) => { answerState = resolve; });
      if (url.includes("/events/")) return Promise.resolve(json({ events: [], next: 0 }));
      if (url.includes("/site/requests/")) return Promise.resolve(json([]));
      return Promise.resolve(json({ user: "learner-one", is_staff: false }));
    }));
    render(<Site round={5506} side="attack" placement="main" />);
    expect(screen.getByText(/^사이트 여는 중 \d+초$/)).toBeTruthy();
    expect(document.querySelector("iframe")).toBeNull();
    answerState(json({ target: { hosts: ["board.com"] } }));
  });
});

describe("a debrief action row's counts (review r55 S7)", () => {
  it("puts the origin on a line of its own so the counts after it stay on one line", () => {
    const facts: Array<[string, string]> = [
      [t("col.origin_ip"), "5.188.10.10"], [t("r32.debrief.fact.requests"), "2건"], [t("r52.col.alerted_requests"), "1건"],
      [t("r32.debrief.fact.blocked"), "0건"], [t("r40.debrief.fact.denied"), "0건"],
    ];
    expect(factLines(facts)).toEqual([facts.slice(0, 1), facts.slice(1)]);
    expect(factLines(facts.slice(1))).toEqual([facts.slice(1)]);
  });
});

describe("a console whose range was returned (review r55 S9)", () => {
  it("says the range was returned once and drops the forfeit button and the panes", async () => {
    rememberRound({
      round: 5509, allocation: 1021, wargame: "board", problem: null, matchup: "pvp", phase: "running", ending: false, starting_since: null,
      players: [{ side: "attack", client: "human", username: "red", bot_name: "", step: "", bot_run: null, left_of_round_s: null }],
      started: "2026-01-01T00:00:00Z", ends_at: null, ended: null, end_reason: "", ended_by: "", ended_by_role: "", operated: true, judge_at: null,
    });
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/events/") || url.includes("/rounds/5509/")) return new Response(JSON.stringify({ errors: [{ path: "", code: "unknown_round" }] }), { status: 404, headers: { "Content-Type": "application/json" } });
      return json([]);
    }));
    const page = render(<RoundDefence params={{ round: "5509" }} />);
    expect(await screen.findByText(t("lobby.closed"))).toBeTruthy();
    expect(page.container.textContent).not.toContain(t("error.unknown_round"));
    expect(screen.queryByText(t("round.forfeit"))).toBeNull();
    expect(document.querySelector(".console-main, .aside")).toBeNull();
  });
});

describe("the staff posture list (review r55 S11)", () => {
  it("shows an empty table without waiting for the wargame read when only test postures exist", async () => {
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/staff/wargames/")) return new Promise<Response>(() => undefined);
      return Promise.resolve(json([{ id: 2, wargame: "board", name: "posture for Acceptance board", waf_files: {} }]));
    }));
    const list = render(<PostureList hrefOf={(id) => `/staff/postures/?id=${id}`} />);
    await waitFor(() => expect(list.container.querySelector("thead")).not.toBeNull());
    expect(list.container.querySelectorAll("tbody tr")).toHaveLength(0);
    expect(list.container.textContent).not.toContain("posture for Acceptance board");
    expect(list.container.querySelector(".loading")).toBeNull();
  });
});
