import { readFileSync } from "node:fs";
import { cleanup, render, screen } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { hasString, t } from "./strings";
import { startingSeconds, StartingFor } from "./console/RoundHeader";
import { Loot } from "./panes/Loot";
import { Origins } from "./panes/Origins";
import { forgetServerClock } from "./api/serverClock";
import { layouts } from "./layouts";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  forgetServerClock();
});

const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });

describe("the start seconds (review r53 W1)", () => {
  it("counts from the server's start time, so both seats show the same seconds", () => {
    expect(startingSeconds("2026-01-01T00:00:00Z", Date.parse("2026-01-01T00:00:07.900Z"))).toBe(7);
    const since = new Date(Date.now() - 6_000).toISOString();
    render(<StartingFor round={77} since={since} />);
    expect(screen.getByText(t("r33.lobby.starting_elapsed", { seconds: 6 }))).toBeTruthy();
  });
});

describe("the IP card (review r53 W5)", () => {
  it("puts the lost IPs on one row of the card and lets the card fit what it holds", async () => {
    const lost = (ip: string, minute: number) => ({ id: ip, label: "RU", ip, spent_at: `2026-01-01T00:0${minute}:00Z`, spent_by: "deny" });
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => json(String(input).includes("/events/")
      ? { events: [], next: 0 }
      : { round: 5, phase: "running", objectives: [], takes_loot: false, origins: [lost("5.188.10.10", 1), lost("181.8.0.10", 2)], remaining: { left: 1, total: 3, origin: { ip: "177.54.0.10", label: "BR" } } })));
    render(<Origins round={5} side="attack" placement="aside-lead" />);
    await screen.findByText("181.8.0.10");
    const terms = [...document.querySelectorAll("dl.kv > dt")].map((term) => term.textContent);
    expect(terms).toEqual([t("origins.current"), `${t("origins.spent")} ${t("common.count", { count: 2 })}`]);
    expect(document.querySelector(".aside-card")).toBeNull();
    expect(layouts.attack.asideHeights.origins).toBeUndefined();
  });
});

describe("the loot guidance (review r53 W6)", () => {
  it("is one line above the box", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => json(String(input).includes("/events/")
      ? { events: [], next: 0 }
      : { phase: "running", ends_at: null, end_reason: null, remaining: { left: 3, origin: null }, origins: [] })));
    render(<Loot round={96} side="attack" placement="main" />);
    await screen.findByLabelText(t("pane.loot"));
    const section = screen.getByText(t("r54.loot.lead")).parentElement!;
    const before = [...section.children].slice(0, [...section.children].findIndex((child) => child.querySelector("textarea")));
    expect(before.map((child) => child.textContent).filter((text) => text !== t("loot.title"))).toEqual([t("r54.loot.lead")]);
    expect(t("r54.loot.lead")).not.toContain("그대로");
    expect(hasString("r23.loot.json_lead")).toBe(false);
  });
});

describe("a debrief rule line (review r53 W8)", () => {
  it("never breaks between a count and what it counts", () => {
    expect(t("r49.debrief.rule_alerts", { rule: "1", signature: "s", count: "1" })).toContain("1회 일치");
    expect(t("r49.debrief.signature_alerts", { signature: "s", count: "1" })).toContain("1회 일치");
    const strings = readFileSync(`${process.cwd()}/../strings/console.json`, "utf-8");
    expect(strings).not.toMatch(/\}회 /);
  });
});

describe("waits that count (review r53 W2, W4)", () => {
  it("names the seconds in the judge and site waits", () => {
    expect(t("r54.score.judging_for", { seconds: 4 })).toContain("4초");
    expect(t("r54.site.opening_for", { seconds: 4 })).toContain("4초");
  });
});
