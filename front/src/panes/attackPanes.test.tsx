import { cleanup, render, screen } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { forgetServerClock } from "../api/serverClock";
import { readableAddress, requestPath } from "./Site";
import { forgetRounds } from "../roundMemory";
import { t } from "../strings";
import { Loot } from "./Loot";
import { Origins } from "./Origins";
import { layouts } from "../layouts";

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

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

describe("the site pane's addresses", () => {
  it("shows the site address decoded, the way a browser shows it", () => {
    expect(readableAddress("http://board.range.fsl.aps.or.kr/search/?q=1%27%20OR%20%271%27=%271")).toBe("http://board.range.fsl.aps.or.kr/search/?q=1' OR '1'='1");
    expect(readableAddress("http://board.range.fsl.aps.or.kr/?q=%E0%A4%A")).toBe("http://board.range.fsl.aps.or.kr/?q=%E0%A4%A");
  });

  it("shows a decoded request path as it arrives, without encoding it again", () => {
    expect(requestPath("http://board.range.fsl.aps.or.kr/search/?q=모니터 받침대")).toBe("/search/?q=모니터 받침대");
    expect(requestPath("http://board.range.fsl.aps.or.kr")).toBe("/");
  });
});

describe("the IP card", () => {
  it("puts the lost IPs on one row of the card and lets the card fit what it holds", async () => {
    const lost = (ip: string, minute: number) => ({ id: ip, label: "RU", ip, spent_at: `2026-01-01T00:0${minute}:00Z`, spent_by: "deny" });
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => json(String(input).includes("/events/")
      ? { events: [], next: 0 }
      : { round: 5, phase: "running", objectives: [], takes_loot: false, origins: [lost("5.188.10.10", 1), lost("181.8.0.10", 2)], remaining: { left: 1, total: 3, origin: { ip: "177.54.0.10", label: "BR" } } })));
    render(<Origins round={5} side="attack" placement="aside-lead" />);
    await screen.findByText("181.8.0.10");
    const terms = [...document.querySelectorAll("dl.kv > dt")].map((term) => term.textContent);
    expect(terms).toEqual([t("origins.current"), t("origins.spent")]);
    expect(document.querySelector(".aside-card")).toBeNull();
    expect(layouts.attack.asideHeights.origins).toBeUndefined();
  });
});

describe("the loot guidance", () => {
  it("is one line above the box", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => json(String(input).includes("/events/")
      ? { events: [], next: 0 }
      : { phase: "running", ends_at: null, end_reason: null, remaining: { left: 3, origin: null }, origins: [] })));
    render(<Loot round={96} side="attack" placement="main" />);
    await screen.findByLabelText(t("pane.loot"));
    const section = screen.getByText(t("loot.lead")).parentElement!;
    const before = [...section.children].slice(0, [...section.children].findIndex((child) => child.querySelector("textarea")));
    expect(before.map((child) => child.textContent).filter((text) => text !== t("loot.title"))).toEqual([t("loot.lead")]);
    expect(t("loot.lead")).not.toContain("그대로");
  });
});
