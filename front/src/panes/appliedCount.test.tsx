import { cleanup, render, waitFor } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { DockTitle, type DockHead } from "../console/dockTitle";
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
  it("names how many versions it holds from the first one, so the header does not change when the list starts to scroll (review r45 C5)", async () => {
    const few = await headOf(62, 1, 1);
    expect(few.at(-1)).toEqual({ title: t("pane.applied"), meta: t("common.count", { count: 2 }), empty: false });
    cleanup();
    const many = await headOf(61, 3, 1);
    expect(many.at(-1)).toEqual({ title: t("pane.applied"), meta: t("common.count", { count: 4 }), empty: false });
  });
});
