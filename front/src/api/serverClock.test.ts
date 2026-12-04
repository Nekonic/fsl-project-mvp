import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { describe, expect, it } from "vitest";

const SRC = join(process.cwd(), "src");
const LOCAL_DURATIONS_ONLY = new Set([
  "api/serverClock.ts",
  "api/client.ts",
  "api/follow.ts",
  "elapsed.ts",
  "panes/Terminal.tsx",
  "panes/RuleBench.tsx",
]);

function sourceFiles(folder: string): string[] {
  return readdirSync(folder).flatMap((name) => {
    const path = join(folder, name);
    if (statSync(path).isDirectory()) return sourceFiles(path);
    return /\.tsx?$/.test(name) && !/\.test\.tsx?$/.test(name) && name !== "schema.d.ts" ? [path] : [];
  });
}

describe("round time", () => {
  it("compares the server's instants with the server's clock: the browser's clock appears only where a local duration is measured", () => {
    const reading = sourceFiles(SRC)
      .map((path) => relative(SRC, path))
      .filter((path) => readFileSync(join(SRC, path), "utf-8").includes("Date.now()"))
      .filter((path) => !LOCAL_DURATIONS_ONLY.has(path));
    expect(reading).toEqual([]);
  });
});
