import { cleanup, render } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { BenchOutcome, type RuleBench } from "./panes/RuleBench";
import { hasString } from "./strings";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("after a rule version is applied (review r51 U1)", () => {
  it("leaves the applied version to the history card, with no sentence above the editor", () => {
    const bench = { busy: null, running: false, problems: [], failure: undefined, passed: true, applied: { version: 2, same_as_tested: false } } as unknown as RuleBench;
    render(<BenchOutcome bench={bench} onReload={() => undefined} />);
    expect(document.body.textContent).toBe("");
    expect(hasString("rules.applied_now")).toBe(false);
  });
});
