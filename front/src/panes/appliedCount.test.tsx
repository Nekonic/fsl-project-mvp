import { cleanup, render, waitFor } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { DockTitle, type DockHead } from "../console/dockTitle";
import { APPLIED_LINES_FIT } from "../layouts";
import { t } from "../strings";
import { RuleVersions } from "./RuleVersions";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function versionsOf(engine: string, count: number) {
  return Array.from({ length: count }, (_, index) => ({
    version: index + 1, applied_at: `2026-12-04T09:0${index}:00Z`, tested: null, same_as_tested: false, sha: `${engine}0000000000${index}`, source: index === 0 ? "setup" : "console",
  }));
}

async function headOf(round: number, waf: number, ids: number): Promise<DockHead[]> {
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    const reply = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
    if (url.includes("/events/")) return reply({ events: [], next: 0 });
    if (url.endsWith("/waf/versions/")) return reply(versionsOf("waf", waf));
    if (url.endsWith("/ids/rules/versions/")) return reply(versionsOf("ids", ids));
    return reply({});
  }));
  const heads: DockHead[] = [];
  const page = render(<DockTitle.Provider value={(head) => heads.push(head)}><RuleVersions round={round} side="defence" placement="aside" /></DockTitle.Provider>);
  await waitFor(() => expect(page.container.querySelectorAll(".row-line:not(.is-reserved)").length).toBe(waf + ids));
  return heads;
}

describe("applied-history card", () => {
  it("names how many versions it holds once they no longer fit", async () => {
    const heads = await headOf(61, 3, 1);
    expect(APPLIED_LINES_FIT).toBeLessThan(4);
    expect(heads.at(-1)).toEqual({ title: t("pane.applied"), meta: t("common.count", { count: 4 }), empty: false });
  });

  it("adds no count while every line fits", async () => {
    const heads = await headOf(62, 1, 1);
    expect(heads.at(-1)?.meta).toBeUndefined();
  });
});
