import { cleanup, render, screen, waitFor } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { t } from "./strings";
import { forgetPressed, notePressed, shownStartingSeconds, StartingFor } from "./console/RoundHeader";
import { follow, FOLLOW_BEFORE_START_EVERY_MS, FOLLOW_EVERY_MS, followUntilStarted } from "./api/follow";
import { forgetServerClock } from "./api/serverClock";
import { ShellFrame } from "./panes/Terminal";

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
