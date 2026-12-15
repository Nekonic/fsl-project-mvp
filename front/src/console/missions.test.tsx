import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { RoundAttack } from "../pages/RoundAttack";
import { RoundDefence } from "../pages/RoundDefence";
import { layouts } from "../layouts";
import { Missions, missionCount } from "../panes/Missions";
import { checkParts, checkText, freshKey } from "../panes/staff/MissionsEditor";
import { forgetRounds } from "../roundMemory";
import { t } from "../strings";
import { railItems } from "./Console";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  forgetRounds();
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

const STEPS = [
  { key: "visit", name: "Visit the site", group: "step" as const, done: true },
  { key: "scan", name: "Scan the ports", group: "step" as const, done: false },
];
const OBJECTIVES = [
  { key: "partial", name: "Some accounts", group: "objective" as const, done: true },
  { key: "admin", name: "The admin account", group: "objective" as const, done: false },
];

const detail = (round: number, matchup: string) => ({
  round, allocation: 900 + round, wargame: "w1", problem: null, matchup, phase: "running", ending: false,
  players: [
    { side: "attack", client: "human", username: "learner", bot_name: "", step: "", bot_run: null, left_of_round_s: null },
    { side: "defence", client: matchup === "sandbox" ? "human" : "bot", username: matchup === "sandbox" ? "learner" : null, bot_name: "", step: "1", bot_run: null, left_of_round_s: null },
  ],
  started: "2026-01-01T00:00:00Z", ends_at: null, ended: null, end_reason: "", ended_by: "", ended_by_role: "", operated: true, judge_at: null,
});

const attackState = (round: number, matchup: string) => ({
  round, matchup, phase: "running", started: null, ends_at: null, end_reason: "",
  brief: { title: "First wargame", summary: "", body: "" }, target: { public_url: "https://w1.range.fsl.aps.or.kr/", hosts: ["w1.range.fsl.aps.or.kr"] },
  objectives: [], origins: [], remaining: { origin: null, left: 3, total: 3, spent: [] }, takes_loot: true,
  missions: matchup === "sandbox" ? [...STEPS, ...OBJECTIVES] : OBJECTIVES,
});

const defenceState = (round: number, matchup: string) => ({
  ...attackState(round, matchup), ids: { version: 1 }, waf: { version: 1 }, alerts_total: 0, mistakes: { counted: false, allowed: 3, left: 3, made: [] },
});

function serve(round: number, matchup: string) {
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url.includes("/events/")) return json({ events: [], next: 0 });
    if (url === `/api/rounds/${round}/`) return json(detail(round, matchup));
    if (url.includes("/attack/state/")) return json(attackState(round, matchup));
    if (url.includes("/defence/state/")) return json(defenceState(round, matchup));
    if (url.startsWith("/api/me/")) return json({ user: "learner", is_staff: false, must_change_password: false, approved: true });
    return json({ errors: [{ path: "", code: "not_found" }] }, 404);
  }));
}

function groupLabels(): string[] {
  return [...document.querySelectorAll(".missions-head")].map((head) => head.textContent ?? "");
}

function railText(): string[] {
  return [...document.querySelectorAll(".rail > *")].map((item) => item.textContent ?? "");
}

describe("the attack memo's missions", () => {
  it("numbers the steps, marks what is done and names a fallen objective 탈취됨", () => {
    render(<Missions lines={[...STEPS, ...OBJECTIVES]} />);

    expect(groupLabels()).toEqual([t("missions.steps"), t("missions.objectives")]);
    const rows = [...document.querySelectorAll(".mission")];
    expect(rows.map((row) => row.classList.contains("is-done"))).toEqual([true, false, true, false]);
    expect(rows[1]?.querySelector(".mission-mark")?.textContent).toBe("2");
    expect(rows[2]?.querySelector(".mission-lost")?.textContent).toBe(t("objective.lost"));
    expect(rows[0]?.querySelector(".mission-lost")).toBeNull();
    expect(missionCount([...STEPS, ...OBJECTIVES])).toEqual({ done: 2, total: 4 });
  });

  it("shows steps and objectives in a sandbox round", async () => {
    serve(81, "sandbox");
    render(<RoundAttack params={{ round: "81" }} />);
    await waitFor(() => expect(groupLabels()).toEqual([t("missions.steps"), t("missions.objectives")]));
  });

  it("shows the objectives only in a round against the defence bot, and the count beside the closed button", async () => {
    serve(82, "atk_vs_bot");
    render(<RoundAttack params={{ round: "82" }} />);
    await waitFor(() => expect(groupLabels()).toEqual([t("missions.objectives")]));
    fireEvent.click(screen.getByRole("button", { name: t("memo.close") }));
    expect(document.querySelector(".memo-count")?.textContent).toBe(t("missions.count", { done: 1, total: 2 }));
  });

  it("never shows the objectives on the defender's memo", async () => {
    serve(83, "def_vs_bot");
    render(<RoundDefence params={{ round: "83" }} />);
    await waitFor(() => expect(document.querySelector(".memo-title")).toBeTruthy());
    expect(document.querySelector(".missions")).toBeNull();
    expect(document.body.textContent).not.toContain("The admin account");
  });
});

describe("the sandbox console", () => {
  it("puts blue tools above red tools with a label for each, and drops the console switch", async () => {
    serve(84, "sandbox");
    render(<RoundAttack params={{ round: "84" }} />);
    await waitFor(() => expect(railText()[0]).toBe(t("side.defence.team")));
    const shown = railText();
    expect(shown.slice(0, 4)).toEqual([t("side.defence.team"), t("pane.kibana"), t("pane.map"), t("pane.terminal_defence")]);
    expect(shown[4]).toBe("");
    expect(shown[5]).toBe(t("side.attack.team"));
    expect(shown.slice(6)).toEqual([t("pane.terminal_kali"), t("pane.site"), t("pane.origins"), t("pane.loot")]);
    expect(screen.queryByRole("link", { name: t("page.defence") })).toBeNull();
    expect(document.querySelector(".rail-btn[aria-selected='true']")?.textContent).toBe(t("pane.terminal_kali"));
  });

  it("opens on Kibana from the defence route and lets the memo follow the open tool's side", async () => {
    serve(85, "sandbox");
    render(<RoundDefence params={{ round: "85" }} />);
    await waitFor(() => expect(document.querySelector(".rail-btn[aria-selected='true']")?.textContent).toBe(t("pane.kibana")));
    await waitFor(() => expect(document.querySelector(".memo-title")).toBeTruthy());
    expect(document.querySelector(".missions")).toBeNull();
    fireEvent.click(screen.getByRole("tab", { name: t("pane.terminal_kali") }));
    await waitFor(() => expect(groupLabels()).toEqual([t("missions.steps"), t("missions.objectives")]));
  });

  it.each([["attack", RoundAttack, "pane.terminal_kali"], ["defence", RoundDefence, "pane.kibana"]] as const)(
    "mounts no console on the %s route until the round says it is a sandbox round", async (_side, Page, opened) => {
      serve(86, "sandbox");
      const served = globalThis.fetch;
      let answerRound: () => void = () => undefined;
      const roundAnswered = new Promise<void>((resolve) => { answerRound = resolve; });
      vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        if (String(input) === "/api/rounds/86/") await roundAnswered;
        return served(input, init);
      }));
      render(<Page params={{ round: "86" }} />);
      await waitFor(() => expect(document.querySelector(".loading")).toBeTruthy());
      expect(document.querySelector(".console")).toBeNull();
      answerRound();
      await waitFor(() => expect(document.querySelector(".rail-btn[aria-selected='true']")?.textContent).toBe(t(opened)));
      expect(railText()[0]).toBe(t("side.defence.team"));
    });

  it("gives every sandbox rail entry the side it belongs to", () => {
    const groups = railItems(layouts.sandbox.rail).map((item) => item.group?.side);
    expect(groups).toEqual(["defence", "defence", "defence", "attack", "attack", "attack", "attack"]);
    expect(layouts.sandbox.rail.map((entry) => entry.pane)).toEqual(["kibana", "map", "terminal_defence", "terminal_kali", "site", "origins", "loot"]);
  });
});

describe("the staff step editor", () => {
  it("reads and writes a check as its kind and value", () => {
    expect(checkParts("request /search/")).toEqual({ kind: "request", value: "/search/" });
    expect(checkParts("loot")).toEqual({ kind: "loot", value: "" });
    expect(checkText("command", " nmap ")).toBe("command nmap");
    expect(checkText("loot", "anything")).toBe("loot");
    expect(freshKey([{ key: "step-2", name: "", check: "loot" }])).toBe("step-3");
    expect(freshKey([{ key: "step-2", name: "", check: "loot" }, { key: "step-3", name: "", check: "loot" }])).toBe("step-4");
  });
});
