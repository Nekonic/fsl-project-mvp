import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { cleanup, render, screen, waitFor } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import table from "@strings/console.json";
import { Debrief } from "./pages/Debrief";
import { Result } from "./pages/Result";
import { RoundLobby } from "./pages/RoundLobby";
import { endReasonText } from "./pages/roundText";
import { Origins } from "./panes/Origins";
import { homeCrumb } from "./nav";
import { t } from "./strings";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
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

const notFound = () => json({ errors: [{ path: "", code: "not_found" }] }, 404);

const LEARNER_DIRS = ["pages", "panes", "console", "shell", "ui"];

const STAFF_PATH = new RegExp("[/]staff[/]");

function sourcesUnder(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return sourcesUnder(path);
    return /\.tsx?$/.test(name) && !/\.test\.tsx?$/.test(name) ? [path] : [];
  });
}

const endedRound = (round: number, matchup: string) => ({ round, allocation: 967, wargame: "corp", problem: null, matchup, phase: "ended", ending: false, players: [],
  started: null, ends_at: null, ended: "2026-01-01T00:10:00Z", end_reason: "forfeit_attack", ended_by: "red", ended_by_role: "opener", operated: true, judge_at: null });

const pendingEmptyScore = { pending: true, objectives: { lost: [], kept: [], weighted: 0 }, free_actions: { by_origin: [] }, mistakes: null };

function heroIcons(): number {
  return document.querySelectorAll(".hero-main svg").length;
}

function crumbs(): string[] {
  return [...document.querySelectorAll(".topnav-crumbs > *:not([aria-hidden])")].map((one) => one.textContent ?? "");
}

describe("no middle dot on a learner screen", () => {
  it("keeps the middle dot out of every string a learner reads", () => {
    const staffOnly = (key: string) => key.startsWith("staff.") || key.startsWith("range.");
    expect(Object.entries(table as Record<string, string>).filter(([key, text]) => !staffOnly(key) && text.includes("·")).map(([key]) => key)).toEqual([]);
  });

  it("joins no learner screen's parts with a middle dot in the code", () => {
    const files = [...LEARNER_DIRS.flatMap((dir) => sourcesUnder(join(__dirname, dir))), join(__dirname, "botRun.ts")].filter((path) => !STAFF_PATH.test(path));
    expect(files.filter((path) => readFileSync(path, "utf8").includes("·")).map((path) => path.slice(__dirname.length + 1))).toEqual([]);
  });

  it("shows the current IP, its region and each lost IP's parts with no middle dot", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      return json({ round: 8, phase: "running", objectives: [], takes_loot: false,
        origins: [{ id: "ru-1", label: "RU", ip: "5.188.10.10", spent_at: "2026-01-01T00:00:00Z", spent_by: "deny" }, { id: "cn-1", label: "CN", ip: "1.2.3.4", spent_at: null, spent_by: "" }],
        remaining: { left: 1, total: 2, origin: { ip: "1.2.3.4", label: "CN" } } });
    }));
    render(<Origins round={8} side="attack" placement="aside-lead" />);
    await screen.findByText("5.188.10.10");
    expect(document.body.textContent).not.toContain("·");
  });

  it("writes the elapsed seconds with no middle dot", () => {
    expect(t("lobby.starting_elapsed", { seconds: 3 })).toBe("시작하는 중 3초");
  });
});

describe("no hero icon and one breadcrumb pattern", () => {
  function answering(matchup: string) {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/events/")) return json({ events: [], next: 0 });
      if (url === "/api/rounds/71/") return json(endedRound(71, matchup));
      if (url === "/api/rounds/71/score/") return json(pendingEmptyScore);
      if (url === "/api/rounds/71/debrief/") return json({ round: 71, matchup, pending: true, steps: {}, card: null, bots: [], objectives: [], timeline: [], score: null });
      if (url === "/api/allocations/967/") return json({ allocation: 967, wargame: "corp", slot: 1, ready: true, objective_fallen: false, expires_at: "2026-01-01T00:30:00Z", closed: null, ended_rounds: 1, rounds: [{ ...endedRound(71, matchup), problem_title: null }] });
      if (url.startsWith("/api/problems/") || url.startsWith("/api/bot-steps/") || url.startsWith("/api/accounts/")) return json([]);
      return notFound();
    }));
  }

  it.each(["pvp", "def_vs_bot", "atk_vs_bot", "sandbox"])("shows %s with no icon beside the title on the range and the result, and no hero on the debrief", async (matchup) => {
    answering(matchup);
    const seen: number[] = [];
    history.replaceState(null, "", `/allocations/967?matchup=${matchup}`);
    render(<RoundLobby params={{ allocation: "967" }} />);
    await waitFor(() => expect(document.querySelector(".hero-title")).toBeTruthy());
    seen.push(heroIcons());
    cleanup();
    render(<Result params={{ round: "71" }} />);
    await waitFor(() => expect(document.querySelector(".hero-title")).toBeTruthy());
    seen.push(heroIcons());
    expect(crumbs()).toEqual([t(homeCrumb), t("allocation.name", { allocation: 967 }), t("result.crumb")]);
    cleanup();
    render(<Debrief params={{ round: "71" }} />);
    await waitFor(() => expect(crumbs()).toEqual([t(homeCrumb), t("allocation.name", { allocation: 967 }), t("result.crumb"), t("page.debrief")]));
    expect(document.querySelector(".hero")).toBeNull();
    expect(seen).toEqual([0, 0]);
  });
});

describe("one wording for a forfeit", () => {
  it("writes a forfeit by its reason alone, whoever pressed it", () => {
    expect(endReasonText({ end_reason: "forfeit_attack", ended_by: "red", ended_by_role: "opener" })).toBe(t("end_reason.forfeit_attack"));
  });
});
