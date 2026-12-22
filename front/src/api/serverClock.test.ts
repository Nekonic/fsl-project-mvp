import { readFileSync } from "node:fs";
import { expect, it, vi } from "vitest";
import { sourceFiles } from "../testing/sources";
import { noteServerDate, serverNow } from "./serverClock";

const LOCAL_DURATIONS_ONLY = ["src/api/client.ts", "src/api/serverClock.ts", "src/elapsed.ts", "src/panes/Terminal.tsx"];

it("knows the server's time to a tenth of a second after a few answers, however wrong the browser's clock is", () => {
  const AHEAD_MS = 7 * 60_000 + 230;
  vi.useFakeTimers({ toFake: ["Date"], now: Date.parse("2026-01-01T00:00:00Z") });
  for (let answer = 0; answer <= 20; answer += 1) {
    const sentAt = Date.now() + answer * 950;
    noteServerDate(new Date(sentAt + 20 + AHEAD_MS).toUTCString(), sentAt, sentAt + 40);
  }
  expect(Math.abs(serverNow() - Date.now() - AHEAD_MS)).toBeLessThan(100);
});

it("reads the browser's clock only where a local duration is measured", () => {
  expect(sourceFiles().filter((path) => readFileSync(path, "utf-8").includes("Date.now()")).sort()).toEqual(LOCAL_DURATIONS_ONLY);
});
