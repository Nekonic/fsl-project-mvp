import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { expect, it, vi } from "vitest";
import { noteServerDate, serverNow } from "./serverClock";

const SRC = join(process.cwd(), "src");
const LOCAL_DURATIONS_ONLY = new Set([
  "api/serverClock.ts",
  "api/client.ts",
  "api/follow.ts",
  "elapsed.ts",
  "panes/Terminal.tsx",
]);

function sourceFiles(folder: string): string[] {
  return readdirSync(folder).flatMap((name) => {
    const path = join(folder, name);
    if (statSync(path).isDirectory()) return name === "testing" ? [] : sourceFiles(path);
    return /\.tsx?$/.test(name) && !/\.test\.tsx?$/.test(name) && name !== "schema.d.ts" ? [path] : [];
  });
}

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
  const reading = sourceFiles(SRC)
    .map((path) => relative(SRC, path))
    .filter((path) => readFileSync(join(SRC, path), "utf-8").includes("Date.now()"));
  expect(reading.filter((path) => !LOCAL_DURATIONS_ONLY.has(path))).toEqual([]);
});
