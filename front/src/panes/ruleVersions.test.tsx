import { cleanup } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { forgetServerClock } from "../api/serverClock";
import { appliedOrder, type EngineVersion } from "./RuleVersions";
import { forgetRounds } from "../roundMemory";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
  forgetRounds();
  forgetServerClock();
  try {
    localStorage.clear();
  } catch {
    return;
  }
  history.replaceState(null, "", "/");
});


describe("applied versions", () => {
  const version = (engine: "waf" | "ids", at: string, source: "setup" | "console", number = 1): EngineVersion =>
    ({ engine, version: number, applied_at: at, tested: null, same_as_tested: true, sha: "a", source });

  it("lists the applied versions in one order however the reads come back", () => {
    const one = [version("ids", "2026-01-01T00:00:00.400Z", "setup"), version("waf", "2026-01-01T00:00:00.100Z", "setup"), version("waf", "2026-01-01T00:05:00Z", "console", 2)];
    const other = [one[1]!, one[2]!, one[0]!];
    const names = (rows: EngineVersion[]) => rows.map((row) => `${row.engine}${row.version}`);
    expect(names(appliedOrder(one))).toEqual(["waf2", "waf1", "ids1"]);
    expect(names(appliedOrder(other))).toEqual(names(appliedOrder(one)));
  });
});
