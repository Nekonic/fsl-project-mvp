import { cleanup, render, screen, waitFor } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ShellFrame } from "./panes/Terminal";
import { t } from "./strings";
import { forgetPressed, notePressed, shownStartingSeconds, StartingFor, startingSeconds } from "./console/RoundHeader";
import { forgetServerClock } from "./api/serverClock";
import { follow } from "./api/follow";
import { FakeEventSource } from "./testing/fakeEventSource";
import { Kibana } from "./panes/Kibana";
import { Site } from "./panes/Site";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
  forgetServerClock();
});

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

describe("while the terminal connects", () => {
  it("counts the seconds on the connecting line", async () => {
    render(<ShellFrame src="about:blank" title="kali" />);
    expect(screen.getByRole("status").textContent).toBe(t("terminal.connecting", { seconds: 0 }));
    await waitFor(() => expect(screen.getByRole("status").textContent).toBe(t("terminal.connecting", { seconds: 1 })), { timeout: 3_000 });
  });
});

describe("the start seconds", () => {
  it("counts from the server's start time, so both seats show the same seconds", () => {
    expect(startingSeconds("2026-01-01T00:00:00Z", Date.parse("2026-01-01T00:00:07.900Z"))).toBe(7);
    const since = new Date(Date.now() - 6_000).toISOString();
    render(<StartingFor round={77} since={since} />);
    expect(screen.getByText(t("lobby.starting_elapsed", { seconds: 6 }))).toBeTruthy();
  });
});

describe("waits that count", () => {
  it("names the seconds in the judge and site waits", () => {
    expect(t("score.judging_for", { seconds: 4 })).toContain("4초");
    expect(t("site.opening_for", { seconds: 4 })).toContain("4초");
  });
});

describe("the start count", () => {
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

  it("starts at 0 on the press after a refused start, whatever the refused one had counted", () => {
    notePressed(5504);
    forgetPressed(5504);
    expect(shownStartingSeconds(5504, new Date(Date.now() - 5_000).toISOString(), Date.now())).toBe(5);
    notePressed(5504);
    expect(shownStartingSeconds(5504, null, Date.now())).toBe(0);
    forgetPressed(5504);
  });

  it("gives the seat that did not press the same seconds from the server's press time", () => {
    const since = new Date(Date.now() - 6_000).toISOString();
    render(<StartingFor round={5502} since={since} />);
    expect(screen.getByText(t("lobby.starting_elapsed", { seconds: 6 }))).toBeTruthy();
    forgetPressed(5502);
  });

  it("follows the round on one event stream from before its start and reads nothing on a timer", async () => {
    const reads: number[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      if (String(input).includes("/events/")) reads.push(Date.now());
      return json({ events: [], next: 0 });
    }));
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval", "Date"] });
    const heard: string[] = [];
    const stopFollowing = follow(5503, (events) => heard.push(...events.map((one) => one.kind)), ["round.starting"]);
    await vi.advanceTimersByTimeAsync(60_000);
    FakeEventSource.live(5503)!.send({ id: 1, kind: "round.starting" });
    expect(reads).toEqual([]);
    expect(heard).toEqual(["round.starting"]);
    expect(FakeEventSource.of(5503)).toHaveLength(1);
    stopFollowing();
  });
});

describe("the terminal's wait", () => {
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

describe("the Kibana pane's wait", () => {
  it("counts its seconds from the first read until Kibana has drawn its page", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url.includes("/kibana/")) return json({ space_url: "about:blank#kibana" });
      return json({ phase: "running", ends_at: null, judge_at: null });
    }));
    render(<Kibana round={5505} side="defence" />);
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

describe("the site pane's wait", () => {
  it("counts its seconds from the moment it opens, while the target's address is still being read", async () => {
    let answerState: (value: Response) => void = () => undefined;
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/state/")) return new Promise<Response>((resolve) => { answerState = resolve; });
      if (url.includes("/events/")) return Promise.resolve(json({ events: [], next: 0 }));
      if (url.includes("/site/requests/")) return Promise.resolve(json([]));
      return Promise.resolve(json({ user: "learner-one", is_staff: false }));
    }));
    render(<Site round={5506} side="attack" />);
    expect(screen.getByText(/^사이트 여는 중 \d+초$/)).toBeTruthy();
    expect(document.querySelector("iframe")).toBeNull();
    answerState(json({ target: { hosts: ["w1.range.fsl.aps.or.kr"] } }));
  });
});
