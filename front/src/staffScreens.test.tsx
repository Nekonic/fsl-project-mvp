import { readdirSync, readFileSync } from "node:fs";
import { cleanup, render } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { SessionContext } from "./api/hooks";
import { Postures } from "./pages/staff/Postures";
import { Range } from "./pages/staff/Range";
import { Users } from "./pages/staff/Users";
import { ProblemEditor } from "./panes/staff/ProblemEditor";
import { WargameEditor } from "./panes/staff/WargameEditor";
import { WargameList } from "./panes/staff/WargameList";
import { t } from "./strings";
import { slopInRendered } from "./testing/slop";

const W2 = JSON.parse(readFileSync("../wargames/w2/wargame.json", "utf-8")) as {
  wargame: { name: string; lead: string; about: string };
  document: { ids_rules: string; benign_requests: Array<{ name: string; expected_status?: number }>; attack_requests: Array<{ name: string; expect?: string }>; objectives: Array<{ key: string }> };
};
const SAVED = "2026-12-18T22:51:23Z";
const SIGNATURES = new Map([...W2.document.ids_rules.matchAll(/msg:"([^"]+)".*?sid:(\d+)/g)].map((found) => [found[2]!, found[1]!]));
const SID_OF: Record<string, string> = { "corp-rogue-admin": "9000201", "corp-option-flip": "9000202", "corp-content-write": "9000203" };
const ANOMALY = "Inbound Anomaly Score Exceeded (Total Score: 5)";

type Shape = "split" | "one line";

function alertOf(engine: "ids" | "waf", rule: string, signature: string, count = 1, shape: Shape = "split") {
  return shape === "split" ? { engine, rule, signature, count } : { alert: `${engine} ${rule} ${signature}`, count };
}

function checkOf(failing: boolean, shape: Shape = "split") {
  const benign = W2.document.benign_requests.map((entry, index) => {
    const refused = failing && index === 3;
    const status = refused ? 403 : entry.expected_status ?? 200;
    return { code: "benign_answered", subject: entry.name, passed: !refused, detail: String(status), note: "answered",
      params: { status, ...(entry.expected_status ? { expected_status: entry.expected_status } : refused ? { expected_status: 200 } : {}), alerts: refused ? [alertOf("waf", "949110", ANOMALY, 2, shape)] : [] } };
  });
  const attacks = W2.document.attack_requests.map((entry, index) => {
    const sid = SID_OF[entry.name]!;
    const missed = failing && index === 1;
    return { code: "attack_alerted", subject: entry.name, passed: !missed, detail: "", note: "alerted",
      params: { expect: entry.expect, alerts: missed ? [alertOf("waf", "949110", ANOMALY, 1, shape)] : [alertOf("ids", sid, SIGNATURES.get(sid)!, 1, shape), alertOf("waf", "949110", ANOMALY, 2, shape)] } };
  });
  const objectives = W2.document.objectives.map((objective, index) => {
    const kept = failing && index === 2;
    return { code: "objective_lost", subject: objective.key, passed: !kept, detail: "", note: kept ? "check_not_printed" : "check_printed", params: {} };
  });
  const lines = [
    { code: "range_ready", subject: "", passed: true, detail: "", note: "", params: {} },
    { code: "target_clock", subject: "", passed: true, detail: "+0.0 s", note: "seconds", params: { seconds: "+0.0" } },
    { code: "judge_file", subject: "check", passed: true, detail: "root 700", note: "raw", params: {} },
    { code: "check_clean", subject: "", passed: true, detail: "nothing lost", note: "", params: {} },
    ...benign, ...attacks, ...objectives,
  ];
  const state = failing ? "failed" : "passed";
  return { wargame: "w2", version: 3, check_state: state, state, allocation: 9, started: SAVED, finished: SAVED, lines };
}

function json(body: unknown, status = 200): Response {
  return new Response(body === undefined ? null : JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

const LISTED = [{ id: "w2", ...W2.wargame, site: "w2.range.example.org", revision: 3, passed_version: 3, deleted: null, waf_files: [],
  version: { number: 3, saved: SAVED, author: "admin", check_state: "passed", check_result: null } }];

function serveWargame(failing: boolean, shape: Shape = "split") {
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url.startsWith("/api/staff/wargames/?") || url === "/api/staff/wargames/") return json(LISTED);
    if (url === "/api/staff/images/") return json([{ id: "image-w2", name: "w2-corp", min_disk: 20, size: 1 }]);
    if (url === "/api/staff/wargames/w2/") return json({ ...LISTED[0], document: W2.document });
    if (url === "/api/staff/wargames/w2/check/") return json(checkOf(failing, shape));
    if (url === "/api/staff/wargames/w2/range/") return json({ errors: [{ path: "range", code: "not_found" }] }, 404);
    if (url.startsWith("/api/bot-steps/")) return json([{ id: "1" }]);
    return json([]);
  }));
}

const RAW = "code, pre, textarea, input, select, option, .mono, [data-raw], .entry-line, .editor-gutter";

function shownTexts(root: Element): Array<{ text: string; at: string }> {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  const found: Array<{ text: string; at: string }> = [];
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const parent = node.parentElement;
    const text = (node.textContent ?? "").trim();
    if (!parent || !text || parent.closest(RAW)) continue;
    found.push({ text, at: parent.className || parent.tagName.toLowerCase() });
  }
  return found;
}

function sloppyTexts(root: Element): string[] {
  return shownTexts(root).flatMap(({ text, at }) => slopInRendered(text).map((why) => `${why}: "${text}" (${at})`));
}

function columnsRepeated(root: Element): string[] {
  return [...root.querySelectorAll(".editor-card table")].flatMap((table) => {
    const rows = [...table.querySelectorAll("tbody tr")].map((row) => [...row.querySelectorAll("td")].map((cell) => (cell.textContent ?? "").trim()));
    const heads = [...table.querySelectorAll("thead th")].map((cell) => (cell.textContent ?? "").trim());
    if (rows.length <= 3) return [];
    return heads.flatMap((head, column) => {
      const cells = rows.map((row) => row[column] ?? "").filter(Boolean);
      const counts = new Map<string, number>();
      for (const cell of cells) counts.set(cell, (counts.get(cell) ?? 0) + 1);
      const [top, times] = [...counts.entries()].sort((one, two) => two[1] - one[1])[0] ?? ["", 0];
      return times >= 4 || times * 2 > rows.length ? [`column "${head}" repeats "${top}" in ${times} of ${rows.length} rows`] : [];
    });
  });
}

function groupTitle(group: Element): Element | null {
  const head = group.matches("details") ? group.querySelector(":scope > summary") : group.querySelector(":scope > .label");
  return head?.firstElementChild ?? head;
}

const UNDER_A_TITLE = ".btn:not(.chip), .badge, th, h1, h2, h3, h4, h5, h6, summary, .editor-group > .label";

function wordsOf(text: string): string[] {
  return text.split(/\s+/).filter((word) => /[가-힣]{2,}|[A-Za-z]{3,}/.test(word));
}

function labelsRepeated(root: Element): string[] {
  return [...root.querySelectorAll(".editor-group, details")].flatMap((group) => {
    const title = groupTitle(group);
    const label = (title?.textContent ?? "").trim();
    if (!title || !label) return [];
    const words = new Set(wordsOf(label));
    return [...group.querySelectorAll(UNDER_A_TITLE)].filter((one) => one !== title && !one.contains(title))
      .map((one) => (one.firstElementChild && one.matches("summary") ? one.firstElementChild : one).textContent?.trim() ?? "")
      .filter((text) => wordsOf(text).some((word) => words.has(word))).map((text) => `group "${label}" holds "${text}"`);
  });
}

function alertsUnnamed(root: Element): string[] {
  return [...root.querySelectorAll(".check-alert-name")].map((one) => (one.textContent ?? "").trim())
    .filter((text) => !/^(IDS|WAF) \S+/.test(text)).map((text) => `an alert row with no engine and rule: "${text}"`);
}

function primariesPerCard(root: Element): string[] {
  return [...root.querySelectorAll(".card")].flatMap((card) => {
    const count = [...card.querySelectorAll(".btn-primary")].filter((button) => button.closest(".card") === card).length;
    return count > 1 ? [`${count} primary buttons in one card: ${[...card.querySelectorAll(".btn-primary")].map((one) => one.textContent).join(", ")}`] : [];
  });
}

function rowsOnlyForOneButton(root: Element): string[] {
  return [...root.querySelectorAll(".publish-row")].filter((row) => row.children.length > 0 && [...row.children].every((child) => child.matches(".publish-end, .publish-note")))
    .map((row) => `a ruled row that only carries ${row.textContent}`);
}

function findings(root: Element): string[] {
  return [...sloppyTexts(root), ...columnsRepeated(root), ...labelsRepeated(root), ...primariesPerCard(root), ...rowsOnlyForOneButton(root), ...alertsUnnamed(root)];
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  history.replaceState(null, "", "/");
});

const me = { user: "operator", approved: true, is_staff: true, must_change_password: false, opens: ["pvp", "def_vs_bot", "atk_vs_bot"] };

describe("staff screens as rendered", () => {
  it.each([[false], [true]])("shows w2's check (failing: %s) with no slop, no repeated column, no label repeated on its button and one primary button", async (failing) => {
    serveWargame(failing);
    const page = render(<WargameEditor wargameId="w2" onSaved={() => undefined} onChanged={() => undefined} onDeleted={() => undefined} />);
    await vi.waitFor(() => expect(page.container.textContent).toContain(SIGNATURES.get("9000201") ? "9000201" : "never"));
    expect(findings(page.container)).toEqual([]);
  });

  it("fails on the check as it was stored before user-orders #221, each alert one line of engine, rule and signature", async () => {
    serveWargame(true, "one line");
    const page = render(<WargameEditor wargameId="w2" onSaved={() => undefined} onChanged={() => undefined} onDeleted={() => undefined} />);
    await vi.waitFor(() => expect(page.container.querySelector(".check-alerts")).not.toBeNull());
    expect(findings(page.container).filter((found) => found.startsWith("an alert row with no engine and rule"))).not.toEqual([]);
  });

  it.each([["w1"], ["w2"]])("shows the mock check of %s, the one the front's dev server and npm run layout serve, with no slop", async (wargame) => {
    const example = JSON.parse(readFileSync(`../wargames/${wargame}/wargame.json`, "utf-8")) as typeof W2;
    const check = JSON.parse(readFileSync(`mock/data/${wargame}-check.json`, "utf-8")) as unknown;
    const listed = [{ ...LISTED[0]!, id: wargame, ...example.wargame }];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.startsWith("/api/staff/wargames/?") || url === "/api/staff/wargames/") return json(listed);
      if (url === "/api/staff/images/") return json([{ id: "image-w2", name: "w2-corp", min_disk: 20, size: 1 }]);
      if (url === `/api/staff/wargames/${wargame}/`) return json({ ...listed[0], document: example.document });
      if (url === `/api/staff/wargames/${wargame}/check/`) return json(check);
      if (url === `/api/staff/wargames/${wargame}/range/`) return json({ errors: [{ path: "range", code: "not_found" }] }, 404);
      return json([]);
    }));
    const page = render(<WargameEditor wargameId={wargame} onSaved={() => undefined} onChanged={() => undefined} onDeleted={() => undefined} />);
    await vi.waitFor(() => expect(page.container.querySelector(".check-groups")).not.toBeNull());
    expect(findings(page.container).filter((found) => found.startsWith("an alert row"))).toEqual([]);
    const attacks = [...page.container.querySelectorAll("details")].find((group) => group.querySelector("summary")?.textContent?.startsWith(t("staff.wargame.check_group.attack_alerted")));
    const unnamed = [...attacks?.querySelectorAll("tbody tr") ?? []].filter((row) => !row.querySelector(".check-alert-name")).map((row) => row.textContent);
    expect(attacks).toBeDefined();
    expect(unnamed).toEqual([]);
  });

  it("says a version's check state in the same words in the wargame list and in the editor", async () => {
    for (const state of ["passed", "failed"] as const) {
      const listed = [{ ...LISTED[0]!, passed_version: state === "passed" ? 3 : null, version: { ...LISTED[0]!.version, check_state: state } }];
      vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.startsWith("/api/staff/wargames/?") || url === "/api/staff/wargames/") return json(listed);
        if (url === "/api/staff/images/") return json([{ id: "image-w2", name: "w2-corp", min_disk: 20, size: 1 }]);
        if (url === "/api/staff/wargames/w2/") return json({ ...listed[0], document: W2.document });
        if (url === "/api/staff/wargames/w2/check/") return json({ ...checkOf(state === "failed"), check_state: state });
        if (url === "/api/staff/wargames/w2/range/") return json({ errors: [{ path: "range", code: "not_found" }] }, 404);
        return json([]);
      }));
      const list = render(<WargameList current="w2" version={0} />);
      await vi.waitFor(() => expect(list.container.textContent).toContain("w2"));
      const listWords = [...list.container.querySelectorAll("li, a")].map((one) => one.textContent ?? "").join(" ");
      cleanup();
      const editor = render(<WargameEditor wargameId="w2" onSaved={() => undefined} onChanged={() => undefined} onDeleted={() => undefined} />);
      const checkButton = () => [...editor.container.querySelectorAll("button")].find((button) => button.textContent === t("staff.wargame.check"));
      await vi.waitFor(() => expect(checkButton()?.parentElement?.textContent).toMatch(/3/));
      const editorWords = (checkButton()?.parentElement?.textContent ?? "").slice(t("staff.wargame.check").length).trim();
      expect(listWords.replace(/\s+/g, "")).toContain(editorWords.replace(/\s+/g, ""));
      cleanup();
    }
  });

  it("shows the problem editor with no slop and one primary button", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.startsWith("/api/staff/problems/12/")) return json({ problem: { id: 12, revision: 1, wargame: "w2", side: "defence", title: "Round", summary: "", body: "", published: false }, round: { posture: null, time_limit_s: 900, bot_steps: ["1"], missions: null }, start_posture: null });
      if (url.startsWith("/api/staff/wargames/")) return json(LISTED);
      if (url.startsWith("/api/bot-steps/")) return json([{ id: "1" }, { id: "2" }]);
      return json([]);
    }));
    const page = render(<ProblemEditor problemId={12} onSaved={() => undefined} onDeleted={() => undefined} />);
    await vi.waitFor(() => expect(page.container.querySelector("input")).not.toBeNull());
    expect(findings(page.container)).toEqual([]);
  });

  it("shows a posture with no slop and one primary button", async () => {
    const files = ["/etc/crs/crs-setup.conf", "/etc/crs/rules/exclusion-rules-before-the-core-rule-set.conf", "/etc/defence/http.conf"];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/staff/wargames/") return json([{ ...LISTED[0], waf_files: files }]);
      if (url === "/api/staff/postures/") return json([{ id: 1, wargame: "w2", name: "baseline", suricata_rules: "", waf_files: { [files[1]!]: "x\n" } }]);
      if (url === "/api/staff/postures/1/") return json({ id: 1, revision: 1, wargame: "w2", name: "baseline", suricata_rules: "", waf_files: { [files[1]!]: "x\n" } });
      return new Promise<Response>(() => undefined);
    }));
    history.replaceState(null, "", "/staff/postures?id=1");
    const page = render(<Postures params={{}} />);
    await vi.waitFor(() => expect(page.container.querySelectorAll(".file-choice")).toHaveLength(3));
    expect(findings(page.container)).toEqual([]);
  });

  it("shows the account list with no slop and one primary button", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.startsWith("/api/staff/blocks/")) return json([]);
      return json([
        { username: "operator", email: "op@example.com", approved: true, disabled: false, is_staff: true, joined: "2026-01-01T00:00:00Z" },
        { username: "learner-one", email: "one@example.com", approved: true, disabled: false, is_staff: false, joined: "2026-01-02T00:00:00Z" },
        { username: "learner-two", email: "two@example.com", approved: false, disabled: true, is_staff: false, joined: "2026-01-03T00:00:00Z" },
        { username: "waiting-one", email: "w@example.com", approved: false, disabled: false, is_staff: false, joined: "2026-01-04T00:00:00Z" },
      ]);
    }));
    const page = render(
      <SessionContext.Provider value={{ me, loading: false, reload: () => undefined, signedIn: () => undefined }}>
        <Users params={{}} />
      </SessionContext.Provider>,
    );
    await vi.waitFor(() => expect(page.container.textContent).toContain("waiting-one"));
    expect(findings(page.container)).toEqual([]);
  });

  it("shows the range page with no slop and one primary button a card", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/staff/range/") return json({ slots: [
        { slot: 1, wargame: "w2", allocation: 81, refill: { state: "idle", reason: "" } },
        { slot: 2, wargame: "w2", allocation: null, refill: { state: "failed", reason: "Quota exceeded for cores: Requested 4, but already used 16 of 16 cores" } },
      ] });
      if (url === "/api/staff/range/pool/") return json({ slots: [
        { slot: 1, wargame: "w2", servers: ["kali", "waf", "infra", "target"].map((host) => ({ host, server: `cr-slot-1-${host}`, status: "ACTIVE", state: "running" })), blocked: [], failures: [] },
        { slot: 2, wargame: "w2", servers: [], blocked: [], failures: ["Resource CREATE failed: Forbidden: Quota exceeded for cores"] },
      ] });
      if (url === "/api/staff/range/fabric/") return json({ clean: true, present: ["cr-ext", "cr-router", "cr-images"], created: [] });
      if (url === "/api/staff/wargames/") return json(LISTED);
      return new Promise<Response>(() => undefined);
    }));
    const page = render(<Range params={{}} />);
    await vi.waitFor(() => expect(page.container.textContent).toContain("cr-router"));
    expect(findings(page.container)).toEqual([]);
  });
});

describe("staff style files", () => {
  const styles = readdirSync("src/theme").filter((name) => name.endsWith(".css")).map((name) => [name, readFileSync(`src/theme/${name}`, "utf-8")] as const);

  it("break no word in the middle: no break-all, and no anywhere-wrap on a table cell that would shrink a column into split words", () => {
    expect(styles.length).toBeGreaterThan(1);
    const broken = styles.flatMap(([name, text]) => [...text.matchAll(/([^{}]+)\{([^{}]*)\}/g)]
      .filter((block) => /word-break\s*:\s*break-all/.test(block[2]!) || (/(\btd\b|\.cell-)/.test(block[1]!) && /overflow-wrap\s*:\s*anywhere/.test(block[2]!)))
      .map((block) => `${name} ${block[1]!.trim()}`));
    expect(broken).toEqual([]);
  });
});
