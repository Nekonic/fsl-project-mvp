import { cleanup, render } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { BenchOutcome, type RuleBench } from "./panes/RuleBench";
import { showAnsweredVersion, withAnsweredVersions, type AppliedVersion } from "./panes/RuleVersions";
import { filesOutsideApplied } from "./panes/Waf";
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

describe("right after a version is applied (review r51 U2)", () => {
  const file = (text: string) => [{ path: "/etc/nginx/defence/corp.com.conf", text }];
  const live = (version: number, text: string, recorded = false) => ({ files: file(text), sha: "s", version, recorded, tested: null, rule_engine: "DetectionOnly" as const, checked: true });

  it("compares the live files only with the files of the same version", () => {
    expect(filesOutsideApplied(live(3, "deny 1.2.3.4;\n"), { version: 2, files: file("") })).toBeNull();
    expect(filesOutsideApplied(live(3, "deny 1.2.3.4;\n"), { version: 3, files: file("") })).toEqual(["corp.com.conf"]);
    expect(filesOutsideApplied(live(3, "", true), { version: 3, files: file("x") })).toBeNull();
  });

  it("keeps the applied version in every reader's count while another reader's older read comes back", () => {
    const version = (number: number) => ({ version: number, applied_at: "2026-12-04T07:00:00Z", tested: 1, same_as_tested: true, sha: "s", source: "console" }) as AppliedVersion;
    showAnsweredVersion(5101, "waf", version(3));
    expect(withAnsweredVersions("5101:waf", [version(1), version(2), version(3)])).toHaveLength(3);
    expect(withAnsweredVersions("5101:waf", [version(1), version(2)])).toHaveLength(3);
  });
});
