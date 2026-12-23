import { readdirSync, readFileSync } from "node:fs";
import { fireEvent, render, screen } from "@testing-library/preact";
import { describe, expect, it, vi } from "vitest";
import console_ from "@strings/console.json";
import { App, SIGNED_IN_KEY } from "./App";
import { t } from "./strings";
import { json, serve } from "./testing/serve";
import { slopInRendered } from "./testing/slop";
import { sourceFiles } from "./testing/sources";

const SAVED = "2026-12-18T22:51:23Z";
const W2 = JSON.parse(readFileSync("../wargames/w2/wargame.json", "utf-8"));
const CHECK = JSON.parse(readFileSync("mock/data/w2-check.json", "utf-8"));
const REFUSED = { engine: "waf", rule: "949110", signature: "Inbound Anomaly Score Exceeded (Total Score: 5)", count: 2 };
const FAILED: Record<string, object> = {
  benign_answered: { passed: false, params: { status: 403, expected_status: 200, alerts: [REFUSED] } },
  attack_alerted: { passed: false, params: { expect: "users_can_register", alerts: [REFUSED] } },
  objective_lost: { passed: false, note: "check_not_printed" },
};
const failing = CHECK.lines.map((line: { code: string }, at: number, lines: Array<{ code: string }>) => (lines[at - 1]?.code === line.code && lines[at - 2]?.code !== line.code ? { ...line, ...FAILED[line.code] } : line));
const LISTED = { id: "w2", ...W2.wargame, site: "w2.example", revision: 3, passed_version: 2, ready_ranges: 1, deleted: null, waf_files: ["/etc/nginx/defence/http.conf"], ids_rules: W2.document.ids_rules, version: { number: 3, saved: SAVED, author: "admin", check_state: "failed", check_result: null } };
const PROBLEM = { id: 12, revision: 1, wargame: "w2", side: "defence", title: "Round", summary: "", body: "", published: false, updated: SAVED };
const account = (username: string, more = {}) => ({ username, email: `${username}@example.com`, approved: true, disabled: false, is_staff: false, joined: SAVED, ...more });
const record = (number: number) => ({ record: number, round_number: number, wargame: "w2", problem: null, problem_title: `Round ${number}`, matchup: "pvp", steps: {}, started: null, ended: SAVED, end_reason: "time_limit", ended_by: "", ended_by_role: "", incomplete: false, attack_player: `red-${number}`, defence_player: `blue-${number}` });

const ANSWERS: Record<string, unknown> = {
  "/api/me/": { user: "operator", is_staff: true, must_change_password: false, approved: true, pending_accounts: 1 },
  "/api/staff/wargames/": [LISTED],
  "/api/staff/wargames/w2/": { ...LISTED, document: W2.document },
  "/api/staff/wargames/w2/check/": { ...CHECK, version: 3, check_state: "failed", state: "failed", lines: failing },
  "/api/staff/images/": [{ id: "image-w2", name: "w2-corp", min_disk: 20, size: 1 }],
  "/api/staff/problems/": [PROBLEM],
  "/api/staff/problems/12/": { problem: PROBLEM, round: { time_limit_s: 900, bot_steps: ["1"], missions: null }, start_posture: null },
  "/api/bot-steps/": [{ id: "1" }, { id: "2" }],
  "/api/staff/users/": [account("operator", { is_staff: true }), account("learner-one"), account("learner-two", { approved: false, disabled: true }), account("waiting-one", { approved: false })],
  "/api/staff/blocks/": [],
  "/api/vpn/profile/": { address: "10.99.0.2/32", endpoint: "vpn.example:51820", targets: [], attached_round: null },
  "/api/records/": [record(2), record(1)],
  "/api/staff/range/": { slots: [
    { slot: 1, wargame: "w2", allocation: 81, opened_by: "learner-one", expires_at: SAVED, refill: { state: "idle", reason: "" } },
    { slot: 2, wargame: "w2", allocation: null, opened_by: null, expires_at: null, refill: { state: "failed", reason: "Quota exceeded for cores: Requested 4, but already used 16 of 16 cores" } },
  ] },
  "/api/staff/range/pool/": { slots: [
    { slot: 1, wargame: "w2", servers: ["kali", "waf", "infra", "target"].map((host) => ({ host, server: `cr-slot-1-${host}`, status: "ACTIVE", state: "running" })), blocked: [], failures: [] },
    { slot: 2, wargame: "w2", servers: [], blocked: [], failures: ["Resource CREATE failed: Forbidden: Quota exceeded for cores"] },
  ] },
  "/api/staff/range/places/": { slots: 2, in_use: 1, most_kept_ready: 2, kept_ready: 1, vcpus: 4, ram_mb: 8192 },
  "/api/staff/range/fabric/": { clean: true, present: ["cr-ext", "cr-router", "cr-images"], created: [] },
};

function open(address: string, more: Record<string, () => Response> = {}): void {
  localStorage.setItem(SIGNED_IN_KEY, "1");
  history.replaceState(null, "", address);
  serve({ ...Object.fromEntries(Object.entries(ANSWERS).map(([path, body]) => [`GET ${path}`, () => json(body)])), ...more });
  render(<App />);
}

const RAW = "code, pre, textarea, input, select, option, .mono, [data-raw], .entry-line, .editor-gutter";
const UNDER_A_TITLE = ".btn:not(.chip), .badge, th, h1, h2, h3, h4, h5, h6, summary, .editor-group > .label";
const all = (selector: string, root: ParentNode = document) => [...root.querySelectorAll(selector)];
const said = (one: Element | null | undefined) => (one?.textContent ?? "").trim();
const wordsOf = (text: string) => text.split(/\s+/).filter((word) => /[가-힣]{2,}|[A-Za-z]{3,}/.test(word));

function sloppyTexts(): string[] {
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  const found: string[] = [];
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const text = (node.textContent ?? "").trim();
    if (text && !node.parentElement?.closest(RAW)) found.push(...slopInRendered(text).map((why) => `${why}: "${text}"`));
  }
  return found;
}

function columnsOfOneValue(): string[] {
  return all(".editor-card table").flatMap((table) => {
    const rows = all("tbody tr", table).map((row) => all("td", row).map(said));
    return all("thead th", table).map(said).filter((_head, column) => {
      const cells = rows.map((row) => row[column] ?? "").filter(Boolean);
      const most = Math.max(0, ...cells.map((cell) => cells.filter((one) => one === cell).length));
      return rows.length > 3 && (most >= 4 || most * 2 > rows.length);
    }).map((head) => `the column "${head}" repeats one value`);
  });
}

function wordsRepeatedUnderTheirTitle(): string[] {
  return all(".editor-group, details").flatMap((group) => {
    const head = group.querySelector(group.matches("details") ? ":scope > summary" : ":scope > .label");
    const title = head?.firstElementChild ?? head;
    const words = new Set(wordsOf(said(title)));
    return all(UNDER_A_TITLE, group).filter((one) => title && one !== title && !one.contains(title))
      .map((one) => said(one.matches("summary") ? one.firstElementChild ?? one : one))
      .filter((text) => wordsOf(text).some((word) => words.has(word))).map((text) => `under "${said(title)}" stands "${text}"`);
  });
}

function findings(): string[] {
  const primaries = (card: Element) => all(".btn-primary", card).filter((button) => button.closest(".card") === card);
  return [
    ...sloppyTexts(), ...columnsOfOneValue(), ...wordsRepeatedUnderTheirTitle(),
    ...all(".card").filter((card) => primaries(card).length > 1).map((card) => `one card has the primary buttons ${primaries(card).map(said).join(", ")}`),
    ...all(".editor-section").filter((row) => row.children.length > 0 && [...row.children].every((child) => child.matches(".btn"))).map((row) => `a row only carries "${said(row)}"`),
    ...all(".check-alert-name").map(said).filter((text) => !/^(IDS|WAF) \S+/.test(text)).map((text) => `an alert with no engine and rule: "${text}"`),
    ...all("h1, .section-title-lg").map((title) => `the page title "${said(title)}"`),
  ];
}

describe("the staff screens as the user ruled them on 2026-12-06 and 2026-12-19", () => {
  it.each([
    ["the failed check of a wargame", "/staff/wargames/w2?tab=check", "WAF 949110"],
    ["a problem with its own WAF and IDS settings open", "/staff/wargames/w2?tab=problems&problem=12", t("staff.problem.start_posture_edit")],
    ["the wargames", "/staff/wargames", t("staff.ready.slots", { slots: 2, in_use: 1 })],
    ["the accounts", "/staff/users", "waiting-one"],
    ["the ranges", "/staff/range", t("range.fabric_present", { names: "cr-ext, cr-router, cr-images" })],
    ["the records", "/records", "Round 2"],
    ["the access settings", "/access", t("access.vpn.endpoint")],
  ])("shows %s with no slop, repeated word or column, second primary button, row for one button, unnamed alert or page title", async (_what, address, ready) => {
    open(address);
    await vi.waitFor(() => expect(document.body.textContent).toContain(ready));
    if (address.includes("problem=")) {
      fireEvent.click(screen.getByText(ready));
      expect(all(".editor-card .editor-text").length).toBeGreaterThan(1);
    }
    expect(findings()).toEqual([]);
  });
});

describe("the accounts that wait for approval", () => {
  it("are counted on any staff screen beside the two menus that lead to them, until none waits", async () => {
    const menus = () => all(".topnav-links a, .side-menu a").filter((link) => ["/staff", "/staff/users"].includes(link.getAttribute("href")!)).map(said);
    open("/staff/range", { "POST /api/staff/users/waiting-one/approve/": () => json(account("waiting-one")) });
    await vi.waitFor(() => expect(menus()).toEqual([`${t("nav.staff")}1`, `${t("nav.staff.users")}1`]));
    fireEvent.click(all('.side-menu a[href="/staff/users"]')[0]!);
    fireEvent.click(await screen.findByText(t("users.approve")));
    await vi.waitFor(() => expect(menus()).toEqual([t("nav.staff"), t("nav.staff.users")]));
  });
});

describe("every screen", () => {
  it("joins no words with a middle dot, in its strings or in its code", () => {
    expect(Object.entries(console_).filter(([, text]) => text.includes("·")).map(([key]) => key)).toEqual([]);
    expect(sourceFiles().filter((path) => readFileSync(path, "utf-8").includes("·"))).toEqual([]);
  });

  it("breaks no word in the middle: no break-all, and no anywhere-wrap on a table cell", () => {
    const blocks = readdirSync("src/theme").filter((name) => name.endsWith(".css")).flatMap((name) => [...readFileSync(`src/theme/${name}`, "utf-8").matchAll(/([^{}]+)\{([^{}]*)\}/g)]);
    expect(blocks.length).toBeGreaterThan(100);
    expect(blocks.filter(([, on, rules]) => /word-break\s*:\s*break-all/.test(rules!) || (/(\btd\b|\.cell-)/.test(on!) && /overflow-wrap\s*:\s*anywhere/.test(rules!))).map(([, on]) => on!.trim())).toEqual([]);
  });
});
