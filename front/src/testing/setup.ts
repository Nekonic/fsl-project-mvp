import { cleanup } from "@testing-library/preact";
import { afterEach, vi } from "vitest";
import { forgetClientWaits } from "../api/client";
import { forgetFollowing } from "../api/follow";
import { forgetReads } from "../api/hooks";
import { forgetServerClock } from "../api/serverClock";
import { forgetRoundReads } from "../console/RoundHeader";
import { forgetEveryElapsed } from "../elapsed";
import { forgetRangeOpening } from "../pages/Home";
import { forgetSubmittedLoot } from "../panes/Loot";
import { forgetRounds } from "../roundMemory";
import { forgetRouting } from "../router";
import { forgetTurnstile } from "../shell/Turnstile";
import { forgetWargames } from "../wargame";
import { FakeEventSource } from "./fakeEventSource";

Object.defineProperty(globalThis, "EventSource", { value: FakeEventSource, writable: true, configurable: true });

const happyDom = (globalThis as unknown as { happyDOM: { settings: { fetch: { interceptor: unknown } } } }).happyDOM;
happyDom.settings.fetch.interceptor = { beforeAsyncRequest: async ({ window }: { window: typeof globalThis }) => new window.Response("") };

const nativeFocus = HTMLElement.prototype.focus;

const EXPIRED = "expires=Thu, 01 Jan 1970 00:00:00 GMT";

function forgetCookies(): void {
  for (const pair of document.cookie.split("; ").filter(Boolean)) {
    const name = pair.split("=")[0];
    document.cookie = `${name}=; ${EXPIRED}`;
    document.cookie = `${name}=; ${EXPIRED}; path=/`;
  }
}

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  HTMLElement.prototype.focus = nativeFocus;
  forgetReads();
  forgetFollowing();
  forgetClientWaits();
  forgetServerClock();
  forgetRoundReads();
  forgetRounds();
  forgetEveryElapsed();
  forgetRangeOpening();
  forgetSubmittedLoot();
  forgetWargames();
  forgetTurnstile();
  FakeEventSource.opened = [];
  localStorage.clear();
  sessionStorage.clear();
  history.replaceState(null, "", "/");
  forgetCookies();
  if (document.cookie) throw new Error(`a cookie outlived the reset after the test: ${document.cookie}`);
  forgetRouting();
  document.title = "";
  document.body.replaceChildren();
});
