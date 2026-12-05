import { cleanup, render } from "@testing-library/preact";
import type { ComponentType } from "preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { SessionContext } from "../api/hooks";
import { t } from "../strings";
import { Access } from "./Access";
import { Records } from "./Records";
import { Postures } from "./staff/Postures";
import { Problems } from "./staff/Problems";
import { Range } from "./staff/Range";
import { Users } from "./staff/Users";
import type { PageProps } from "../routes";

function json(body: unknown): Response {
  return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
}

const me = { user: "operator", approved: true, is_staff: true, must_change_password: false, opens: ["pvp", "def_vs_bot", "atk_vs_bot"] };

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  history.replaceState(null, "", "/");
});

const PAGES: Array<[string, ComponentType<PageProps>, string, string[]]> = [
  ["users", Users, "/staff/users", []],
  ["problems", Problems, "/staff/problems", ["staff.import", "staff.problems.new"]],
  ["postures", Postures, "/staff/postures", ["staff.postures.new"]],
  ["range", Range, "/staff/range", []],
  ["records", Records, "/records", []],
  ["access", Access, "/access", []],
];

describe("list pages carry no page title the top menu and the breadcrumb already show (2026-12-06)", () => {
  it.each(PAGES)("%s starts with its action buttons or its first card", async (_name, Page, path, actions) => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url.startsWith("/api/staff/range/?") || url === "/api/staff/range/") return json({ slots: [] });
      if (url.startsWith("/api/staff/range/") || url.startsWith("/api/vpn/")) return new Response(JSON.stringify({ code: "not_found" }), { status: 404, headers: { "Content-Type": "application/json" } });
      return json([]);
    }));
    history.replaceState(null, "", path);
    const page = render(
      <SessionContext.Provider value={{ me, loading: false, reload: () => undefined, signedIn: () => undefined }}>
        <Page params={{}} />
      </SessionContext.Provider>,
    );
    await vi.waitFor(() => expect(page.container.querySelector(".page-body, main")).toBeTruthy());
    expect(page.container.querySelectorAll("h1, .section-title-lg")).toHaveLength(0);
    const first = page.container.querySelector(".section-head");
    expect(first ? [...first.querySelectorAll(".section-actions > *")].map((node) => node.textContent).filter(Boolean) : []).toEqual(actions.map((key) => t(key as "staff.problems.new")));
  });
});
