import { readFileSync } from "node:fs";
import { act, cleanup, fireEvent, render } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { navigate } from "../../router";
import { t } from "../../strings";
import { ProblemEditor } from "./ProblemEditor";
import { WargameEditor } from "./WargameEditor";
import { WargameList } from "./WargameList";
import { allocationStream, FakeEventSource, sayOn } from "../../testing/fakeEventSource";

const W1 = JSON.parse(readFileSync("../wargames/w1/wargame.json", "utf-8")) as { wargame: { name: string; lead: string; about: string }; document: Record<string, unknown> & { attack_requests: Array<{ name: string; title: string }> } };
const SAVED = "2026-12-09T22:51:23Z";
const IMAGE = W1.document.image as string;

function json(body: unknown, status = 200): Response {
  return new Response(body === undefined ? null : JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function stored(id = "w1", revision = 4) {
  return {
    id, ...W1.wargame, site: `${id}.range.example.org`, revision, passed_version: 1, document: W1.document,
    version: { number: 1, saved: SAVED, author: "admin", check_state: "passed", check_result: null },
  };
}

const LINES = [
  { id: "w1", name: "First wargame", lead: "", about: "", site: "w1.range.example.org", revision: 4, passed_version: 1, deleted: null, waf_files: [], version: { number: 2, saved: SAVED, author: "admin", check_state: "failed", check_result: null } },
  { id: "w2", name: "Second wargame", lead: "", about: "", site: "w2.range.example.org", revision: 1, passed_version: null, deleted: null, waf_files: [], version: { number: 1, saved: SAVED, author: "admin", check_state: "unchecked", check_result: null } },
];

const CHECK = {
  wargame: "w1", version: 1, check_state: "failed", state: "failed", allocation: 9, started: SAVED, finished: SAVED,
  lines: [
    { code: "range_ready", subject: "", passed: true, detail: "", note: "", params: {} },
    { code: "attack_alerted", subject: "board-sqli-search", passed: false, detail: "expect 'SQL': no alert", note: "alerted", params: { expect: "SQL", alerts: [] } },
    { code: "objective_lost", subject: "board-auth-user-admin", passed: true, detail: "taken by board-sqli-orderby-sqlmap", note: "taken", params: { requests: ["board-sqli-orderby-sqlmap"] } },
  ],
};

const RANGE = { wargame: "w1", version: 1, allocation: 1488, outdated: false, site: "https://w1.range.example.org", opened: SAVED, expires_at: "2099-01-01T00:00:00Z", closed: null, closed_reason: "" };
const CLOSED = { ...RANGE, state: "closed", closed: SAVED, closed_reason: "ended_by_operator" };

const ANSWER = {
  kind: "attack", version: 1, marker: "try-1", status: null, body: "| admin | x |", truncated: false, answered: null,
  alerts: [
    { engine: "ids", rule: "9000001", signature: "SQLi attempt - URI", count: 2080 },
    { engine: "waf", rule: "942100", signature: "SQL Injection Attack Detected via libinjection", count: 2182 },
  ],
  alerts_waited_seconds: 5.6, lost: [{ key: "board-auth-user-admin", name: "게시판 관리자 계정 탈취" }], already_lost: [], judge_error: "",
};

interface Sent { method: string; url: string; body: unknown }

function serve(answers: (method: string, url: string, body: unknown) => Response | Promise<Response> | undefined = () => undefined) {
  const sent: Sent[] = [];
  let rangeState: string | null = null;
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    const body = init?.body ? JSON.parse(String(init.body)) as unknown : undefined;
    sent.push({ method, url, body });
    const given = answers(method, url, body);
    if (given) return given;
    if (url.startsWith("/api/staff/wargames/?")) return json(LINES);
    if (url === "/api/staff/wargames/") return method === "POST" ? json({ ...stored("w3", 1), ...(body as object) }, 201) : json(LINES);
    if (url === "/api/staff/images/") return json([{ id: IMAGE, name: "w1-board-v3", min_disk: 20, size: 1 }]);
    if (url === "/api/staff/wargames/w1/") return json(stored());
    if (url === "/api/staff/wargames/w1/check/") return json(CHECK);
    if (url === "/api/staff/wargames/w1/range/") {
      if (method === "POST") rangeState = "building";
      else if (rangeState === "building") rangeState = "ready";
      if (method === "DELETE") return json(undefined, 204);
      return rangeState ? json({ ...RANGE, state: rangeState }, method === "POST" ? 201 : 200) : json({ errors: [{ path: "range", code: "not_found" }] }, 404);
    }
    if (url === "/api/staff/wargames/w1/range/try/") return json(ANSWER);
    if (url.startsWith("/api/bot-steps/")) return json([{ id: "1" }]);
    return json([]);
  }));
  return sent;
}

function editor(wargameId: string | null = "w1") {
  return render(<WargameEditor wargameId={wargameId} onSaved={() => undefined} onChanged={() => undefined} onDeleted={() => undefined} />);
}

function rowsOf(root: Element): Element[] {
  return [...root.querySelectorAll(".entry-row")];
}

function attackRow(root: Element, name: string): Element {
  return rowsOf(root)[(W1.document.benign_requests as unknown[]).length + W1.document.attack_requests.findIndex((entry) => entry.name === name)]!;
}

function ranges(sent: Sent[]): string[] {
  return sent.filter((one) => one.url.startsWith("/api/staff/wargames/w1/range/") && one.method !== "GET").map((one) => `${one.method} ${one.url}`);
}

function buttonsNamed(root: Element, name: string): HTMLButtonElement[] {
  return [...root.querySelectorAll("button")].filter((button) => button.textContent === name);
}

function addUnder(root: Element, title: string): HTMLButtonElement {
  const group = [...root.querySelectorAll(".editor-group")].find((one) => one.querySelector(":scope > .label")?.textContent === title)!;
  return buttonsNamed(group, t("staff.wargame.request_add"))[0]!;
}

function panel(root: Element, tab: string): Element {
  return root.querySelector(`.tab-panel[aria-label="${tab}"]`)!;
}

function labelled(root: Element, label: string): HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement {
  const field = [...root.querySelectorAll("label.field")].find((one) => one.querySelector(".field-label")?.textContent === label);
  const found = field?.querySelector("input, select, textarea");
  if (!found) throw new Error(`no field ${label}`);
  return found as HTMLInputElement;
}

const CHECKED_STREAM = allocationStream(CHECK.allocation);
const RANGE_STREAM = allocationStream(RANGE.allocation);
const MOVED = { ready: false, closed: false, settled: false };

async function streamOpen(path: string) {
  await vi.waitFor(() => expect(FakeEventSource.liveAt(path)).toBeTruthy());
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  history.replaceState(null, "", "/");
  FakeEventSource.opened.length = 0;
});

describe("wargame editor", () => {
  it("starts a new wargame empty, on port 80, with no starting IDS rules, and shows the site its number will answer on", async () => {
    serve();
    const page = render(<WargameEditor wargameId={null} onSaved={() => undefined} onChanged={() => undefined} onDeleted={() => undefined} />);
    await vi.waitFor(() => expect(page.container.textContent).toContain("w3.range.example.org"));
    expect((labelled(page.container, t("staff.wargame.name")) as HTMLInputElement).value).toBe("");
    expect(labelled(page.container, t("staff.wargame.port")).value).toBe("80");
    expect(page.container.querySelector<HTMLTextAreaElement>(".editor-text")!.value).toBe("");
    expect(page.container.textContent).toContain(t("staff.wargame.save_first"));
    fireEvent.click(addUnder(page.container, t("staff.wargame.benign")));
    expect(buttonsNamed(page.container, t("staff.wargame.try"))[0]!.disabled).toBe(true);
    expect(buttonsNamed(page.container, t("staff.wargame.check"))[0]!.disabled).toBe(true);
  });

  it("holds each part of the wargame under its own tab, and shows only the tab in the address", async () => {
    serve();
    const page = render(<WargameEditor wargameId="w1" onSaved={() => undefined} onChanged={() => undefined} onDeleted={() => undefined}><p>problems here</p></WargameEditor>);
    await vi.waitFor(() => expect(page.container.textContent).toContain(W1.wargame.name));
    expect([...page.container.querySelectorAll(".tab")].map((tab) => tab.textContent)).toEqual(["사이트", "목표", "요청", "IDS 룰", "미션", "점검", "문제"]);
    const held = Object.fromEntries([...page.container.querySelectorAll(".tab-panel")].map((panel) => [panel.getAttribute("aria-label"),
      [...panel.querySelectorAll(".field-label, .editor-group > .label")].map((label) => label.textContent ?? "").filter((label) => label !== t("staff.wargame.expect"))]));
    expect(held["사이트"]).toEqual([t("staff.wargame.name"), t("staff.wargame.tech"), t("staff.wargame.about"), t("staff.wargame.image"), t("staff.wargame.port"), t("staff.wargame.site")]);
    expect(held["목표"]).toEqual([t("staff.wargame.min_matched"), t("staff.wargame.account"), t("staff.wargame.coverage")]);
    expect(held["요청"]).toEqual(expect.arrayContaining([t("staff.wargame.benign"), t("staff.wargame.attack")]));
    expect(held["IDS 룰"]).toEqual([]);
    expect(panel(page.container, "IDS 룰").querySelector(`[aria-label="${t("staff.wargame.ids_rules")}"]`)).not.toBeNull();
    expect(held["미션"]).toEqual([t("staff.wargame.missions")]);
    expect(buttonsNamed(panel(page.container, "점검"), t("staff.wargame.check"))).toHaveLength(1);
    const shown = () => [...page.container.querySelectorAll(".tab-panel:not([hidden])")].map((one) => one.getAttribute("aria-label"));
    expect(shown()).toEqual(["사이트"]);
    act(() => navigate("/staff/wargames/w1?tab=missions"));
    expect(shown()).toEqual(["미션"]);
    expect(page.container.querySelector(".tab[aria-current]")!.textContent).toBe("미션");
    expect(page.container.textContent).not.toContain("problems here");
    act(() => navigate("/staff/wargames/w1?tab=problems"));
    expect(shown()).toEqual([]);
    expect(page.container.textContent).toContain("problems here");
  });

  it("opens an example with its stored document in every field", async () => {
    serve();
    const page = render(<WargameEditor wargameId="w1" onSaved={() => undefined} onChanged={() => undefined} onDeleted={() => undefined} />);
    await vi.waitFor(() => expect(labelled(page.container, t("staff.wargame.image")).value).toBe(IMAGE));
    expect(page.container.textContent).toContain("w1.range.example.org");
    expect(page.container.querySelector<HTMLTextAreaElement>(".editor-text")!.value).toContain("SQLi attempt");
    expect(page.container.querySelectorAll(`input[aria-label="${t("staff.wargame.objective_name")}"]`)).toHaveLength(3);
    expect(page.container.querySelectorAll(`input[aria-label="${t("staff.round.mission_name")}"]`)).toHaveLength(5);
    expect(page.container.querySelectorAll(".entry-row")).toHaveLength((W1.document.benign_requests as unknown[]).length + W1.document.attack_requests.length);
    expect(page.container.textContent).toContain("GET /search/");
    expect(buttonsNamed(page.container, t("staff.save"))[0]!.disabled).toBe(true);
  });

  it("saves with the revision it read and shows a stale revision plainly with a reload", async () => {
    const sent = serve((method, url) => (method === "PUT" && url === "/api/staff/wargames/w1/"
      ? json({ errors: [{ path: "", code: "stale_revision", params: { current_revision: 5 } }] }, 409) : undefined));
    const page = render(<WargameEditor wargameId="w1" onSaved={() => undefined} onChanged={() => undefined} onDeleted={() => undefined} />);
    await vi.waitFor(() => expect((labelled(page.container, t("staff.wargame.name")) as HTMLInputElement).value).toBe(W1.wargame.name));
    fireEvent.input(labelled(page.container, t("staff.wargame.name")), { target: { value: "Renamed wargame" } });
    fireEvent.click(buttonsNamed(page.container, t("staff.save"))[0]!);
    await vi.waitFor(() => expect(page.container.textContent).toContain(t("staff.wargame.stale")));
    const put = sent.find((one) => one.method === "PUT")!;
    expect((put.body as { base_revision: number }).base_revision).toBe(4);
    expect((put.body as { document: { judge_files: string[] } }).document.judge_files).toEqual(["reset"]);
    expect(page.container.textContent).toContain(t("staff.stale_now", { revision: "5" }));
    expect(buttonsNamed(page.container, t("common.reload"))).toHaveLength(1);
    expect(page.container.querySelector(".error-list")).toBeNull();
  });

  it("opens the writing range on the first 보내 보기, sends the row without its name or aimed objectives, and lists the alerts grouped", async () => {
    const sent = serve();
    const page = render(<WargameEditor wargameId="w1" onSaved={() => undefined} onChanged={() => undefined} onDeleted={() => undefined} />);
    await vi.waitFor(() => expect(page.container.querySelectorAll(".entry-row").length).toBeGreaterThan(0));
    const sqlmap = W1.document.attack_requests.findIndex((entry) => entry.name === "board-sqli-orderby-sqlmap");
    const row = page.container.querySelectorAll(".entry-row")[(W1.document.benign_requests as unknown[]).length + sqlmap]!;
    fireEvent.click(buttonsNamed(row, t("staff.wargame.try"))[0]!);
    await vi.waitFor(() => expect(row.textContent).toContain("SQL Injection Attack Detected via libinjection"), { timeout: 8000 });
    expect(sent.some((one) => one.method === "POST" && one.url === "/api/staff/wargames/w1/range/")).toBe(true);
    const tried = sent.find((one) => one.url === "/api/staff/wargames/w1/range/try/")!.body as { kind: string; entry: Record<string, unknown> };
    expect(tried.kind).toBe("attack");
    expect(tried.entry.tool).toBe("sqlmap");
    expect(Object.keys(tried.entry)).not.toContain("name");
    expect(Object.keys(tried.entry)).not.toContain("objectives");
    expect(row.querySelectorAll("tbody tr")).toHaveLength(2);
    expect(row.textContent).toContain(t("staff.wargame.try.count", { count: 2080 }));
    expect(row.textContent).toContain("게시판 관리자 계정 탈취");
    fireEvent.click(buttonsNamed(row, t("staff.wargame.pick"))[0]!);
    expect((labelled(row, t("staff.wargame.expect")) as HTMLInputElement).value).toBe("SQLi attempt - URI");
    await vi.waitFor(() => expect(page.container.textContent).toContain(t("staff.wargame.range.ready")));
    act(() => navigate("/staff/wargames/w1?tab=site"));
    act(() => navigate("/staff/wargames/w1?tab=requests"));
    expect(row.isConnected).toBe(true);
    expect(row.textContent).toContain("SQL Injection Attack Detected via libinjection");
    expect(sent.filter((one) => one.url === "/api/staff/wargames/w1/range/try/")).toHaveLength(1);
  }, 15000);

  it("groups the check's lines, opens only a group with a failure, names each row by its request title or objective, and marks only what failed", async () => {
    serve();
    const page = editor();
    await vi.waitFor(() => expect(page.container.querySelectorAll(".check-group")).toHaveLength(3));
    const groups = [...page.container.querySelectorAll(".check-group")].map((group) => [group.querySelector(".check-group-title")!.textContent, (group as HTMLDetailsElement).open]);
    expect(groups).toEqual([[t("staff.wargame.check_group.prepare"), false], [t("staff.wargame.check_group.attack_alerted"), true], [t("staff.wargame.check_group.objective_lost"), false]]);
    const attack = page.container.querySelectorAll(".check-group")[1]!;
    expect([...attack.querySelectorAll("tbody tr")].map((row) => [...row.querySelectorAll("td")].map((cell) => cell.textContent)))
      .toEqual([["검색창 SQL 인젝션", t("mark.no"), t("staff.wargame.check_note.no_alert")]]);
    const objective = page.container.querySelectorAll(".check-group")[2]!;
    expect([...objective.querySelectorAll("tbody tr")].map((row) => [...row.querySelectorAll("td")].map((cell) => cell.textContent))).toEqual([["게시판 관리자 계정 탈취"]]);
    expect(page.container.querySelector(".check-group")!.textContent).toContain(t("staff.wargame.check_line.range_ready"));
    expect(page.container.textContent).toContain(t("staff.wargame.check_state.failed"));
  });

  it("keeps an edit made while a check runs when the check ends", async () => {
    let reads = 0;
    serve((method, url) => {
      if (url !== "/api/staff/wargames/w1/check/" || method !== "GET") return undefined;
      reads += 1;
      return json(reads < 2 ? { ...CHECK, state: "running", check_state: "unchecked", lines: [] } : CHECK);
    });
    const page = editor();
    await vi.waitFor(() => expect((labelled(page.container, t("staff.wargame.name")) as HTMLInputElement).value).toBe(W1.wargame.name));
    fireEvent.input(labelled(page.container, t("staff.wargame.name")), { target: { value: "Renamed wargame" } });
    await streamOpen(CHECKED_STREAM);
    sayOn(CHECKED_STREAM, MOVED);
    await vi.waitFor(() => expect(page.container.textContent).toContain(t("staff.wargame.check_state.failed")));
    await new Promise((done) => setTimeout(done, 300));
    expect((labelled(page.container, t("staff.wargame.name")) as HTMLInputElement).value).toBe("Renamed wargame");
    expect(buttonsNamed(page.container, t("staff.save"))[0]!.disabled).toBe(false);
  }, 15000);

  it("tells the list once when a running check ends", async () => {
    let reads = 0;
    serve((method, url) => {
      if (url !== "/api/staff/wargames/w1/check/" || method !== "GET") return undefined;
      reads += 1;
      return json(reads < 2 ? { ...CHECK, state: "running", check_state: "unchecked", lines: [] } : CHECK);
    });
    const changed = vi.fn();
    const page = render(<WargameEditor wargameId="w1" onSaved={() => undefined} onChanged={changed} onDeleted={() => undefined} />);
    await streamOpen(CHECKED_STREAM);
    await new Promise((done) => setTimeout(done, 200));
    expect(reads).toBe(1);
    sayOn(CHECKED_STREAM, MOVED);
    await vi.waitFor(() => expect(page.container.textContent).toContain(t("staff.wargame.check_state.failed")));
    expect(changed).toHaveBeenCalledTimes(1);
    await vi.waitFor(() => expect(FakeEventSource.liveAt(CHECKED_STREAM)).toBeUndefined());
  });

  it("drops a failed read of a running check once a later read answers", async () => {
    let reads = 0;
    serve((method, url) => {
      if (url !== "/api/staff/wargames/w1/check/" || method !== "GET") return undefined;
      reads += 1;
      if (reads === 2) throw new TypeError("network down");
      return json(reads < 2 ? { ...CHECK, state: "running", check_state: "unchecked", lines: [] } : { ...CHECK, state: "finished", check_state: "passed" });
    });
    const page = editor();
    await streamOpen(CHECKED_STREAM);
    sayOn(CHECKED_STREAM, MOVED);
    await vi.waitFor(() => expect(page.container.textContent).toContain(t("error.network")));
    sayOn(CHECKED_STREAM, MOVED);
    await vi.waitFor(() => expect(page.container.textContent).toContain(t("staff.wargame.check_state.passed")));
    expect(page.container.textContent).not.toContain(t("error.network"));
  });

  it("sends nothing once the editor is left while the range builds", async () => {
    let built = false;
    let opened = false;
    const sent = serve((method, url) => {
      if (url !== "/api/staff/wargames/w1/range/") return undefined;
      if (method === "POST") {
        opened = true;
        return json({ ...RANGE, state: "building" }, 201);
      }
      return opened ? json({ ...RANGE, state: built ? "ready" : "building" }) : json({ errors: [{ path: "range", code: "not_found" }] }, 404);
    });
    const page = editor();
    await vi.waitFor(() => expect(rowsOf(page.container).length).toBeGreaterThan(0));
    fireEvent.click(buttonsNamed(rowsOf(page.container)[0]!, t("staff.wargame.try"))[0]!);
    await vi.waitFor(() => expect(ranges(sent)).toContain("POST /api/staff/wargames/w1/range/"));
    await streamOpen(RANGE_STREAM);
    const waiting = FakeEventSource.liveAt(RANGE_STREAM)!;
    page.unmount();
    built = true;
    waiting.said(MOVED);
    await new Promise((done) => setTimeout(done, 300));
    expect(waiting.closed).toBe(true);
    expect(ranges(sent)).not.toContain("POST /api/staff/wargames/w1/range/try/");
  });

  it("shows the range building and holds its open button from the press of 보내 보기, before the range is made", async () => {
    let made: (answer: Response) => void = () => undefined;
    const sent = serve((method, url) => {
      if (url !== "/api/staff/wargames/w1/range/") return undefined;
      if (method === "POST") return new Promise<Response>((done) => { made = done; });
      return json({ errors: [{ path: "range", code: "not_found" }] }, 404);
    });
    const page = editor();
    await vi.waitFor(() => expect(buttonsNamed(page.container, t("staff.wargame.range_open"))).toHaveLength(1));
    fireEvent.click(buttonsNamed(rowsOf(page.container)[0]!, t("staff.wargame.try"))[0]!);
    await vi.waitFor(() => expect(ranges(sent)).toContain("POST /api/staff/wargames/w1/range/"));
    await vi.waitFor(() => expect(page.container.textContent).toContain(t("staff.wargame.range.building", { elapsed: "00:00" })));
    expect(buttonsNamed(page.container, t("staff.wargame.range_open")).every((button) => button.disabled)).toBe(true);
    made(json({ ...RANGE, state: "ready" }, 201));
    await vi.waitFor(() => expect(ranges(sent)).toContain("POST /api/staff/wargames/w1/range/try/"));
  });

  it("puts range 열기 under what the range is for, 보내 보기", async () => {
    serve((_method, url) => (url === "/api/staff/wargames/w1/range/" ? json({ errors: [{ path: "range", code: "not_found" }] }, 404) : undefined));
    const page = editor();
    await vi.waitFor(() => expect(buttonsNamed(page.container, t("staff.wargame.range_open"))).toHaveLength(1));
    const group = buttonsNamed(page.container, t("staff.wargame.range_open"))[0]!.closest(".editor-group");
    expect(group?.querySelector(".label")?.textContent).toBe(t("staff.wargame.try"));
  });

  it("shows the range building at once when range 열기 is pressed", async () => {
    let made: (answer: Response) => void = () => undefined;
    let posted = false;
    serve((method, url) => {
      if (url !== "/api/staff/wargames/w1/range/") return undefined;
      if (method === "POST") {
        posted = true;
        return new Promise<Response>((done) => { made = done; });
      }
      return posted ? json({ ...RANGE, state: "building" }) : json({ errors: [{ path: "range", code: "not_found" }] }, 404);
    });
    const page = editor();
    await vi.waitFor(() => expect(buttonsNamed(page.container, t("staff.wargame.range_open"))).toHaveLength(1));
    fireEvent.click(buttonsNamed(page.container, t("staff.wargame.range_open"))[0]!);
    await vi.waitFor(() => expect(page.container.textContent).toContain(t("staff.wargame.range.building", { elapsed: "00:00" })));
    expect(buttonsNamed(page.container, t("staff.wargame.range_open"))[0]!.disabled).toBe(true);
    await vi.waitFor(() => expect(posted).toBe(true));
    made(json({ ...RANGE, state: "building" }, 201));
    await vi.waitFor(() => expect(buttonsNamed(page.container, t("staff.wargame.range_close"))).toHaveLength(1));
  });

  it("reads a building range once, then only when its stream says it moved, while a 보내 보기 waits on it, and sends once it is ready", async () => {
    let posted = false;
    let built = false;
    let reads = 0;
    const sent = serve((method, url) => {
      if (url !== "/api/staff/wargames/w1/range/") return undefined;
      if (method === "POST") {
        posted = true;
        return json({ ...RANGE, state: "building" }, 201);
      }
      if (!posted) return json({ errors: [{ path: "range", code: "not_found" }] }, 404);
      reads += 1;
      return json({ ...RANGE, state: built ? "ready" : "building" });
    });
    const page = editor();
    await vi.waitFor(() => expect(rowsOf(page.container).length).toBeGreaterThan(0));
    fireEvent.click(buttonsNamed(rowsOf(page.container)[0]!, t("staff.wargame.try"))[0]!);
    await streamOpen(RANGE_STREAM);
    await new Promise((done) => setTimeout(done, 300));
    expect(reads).toBe(1);
    sayOn(RANGE_STREAM, MOVED);
    await vi.waitFor(() => expect(reads).toBe(2));
    expect(ranges(sent)).not.toContain("POST /api/staff/wargames/w1/range/try/");
    built = true;
    sayOn(RANGE_STREAM, { ...MOVED, ready: true });
    await vi.waitFor(() => expect(ranges(sent)).toContain("POST /api/staff/wargames/w1/range/try/"));
    page.unmount();
  });

  it("says a range is of an earlier version and opens a new one before it sends", async () => {
    let closed = false;
    let reopened = false;
    const sent = serve((method, url) => {
      if (url !== "/api/staff/wargames/w1/range/") return undefined;
      if (method === "DELETE") {
        closed = true;
        return json(undefined, 204);
      }
      if (method === "POST") {
        reopened = true;
        return json({ ...RANGE, version: 2, state: "ready" }, 201);
      }
      return json(reopened ? { ...RANGE, version: 2, state: "ready" } : closed ? CLOSED : { ...RANGE, state: "ready", outdated: true });
    });
    const page = editor();
    await vi.waitFor(() => expect(page.container.textContent).toContain(t("staff.wargame.range.outdated")));
    expect(buttonsNamed(page.container, t("staff.wargame.range_reopen"))).toHaveLength(1);
    const row = attackRow(page.container, "board-sqli-orderby-sqlmap");
    fireEvent.click(buttonsNamed(row, t("staff.wargame.try"))[0]!);
    await vi.waitFor(() => expect(row.textContent).toContain("SQL Injection Attack Detected via libinjection"), { timeout: 8000 });
    expect(ranges(sent)).toEqual(["DELETE /api/staff/wargames/w1/range/", "POST /api/staff/wargames/w1/range/", "POST /api/staff/wargames/w1/range/try/"]);
    expect(page.container.textContent).not.toContain(t("staff.wargame.range.outdated"));
  }, 15000);

  it("reads the range again after a save, so a range the save made outdated says so at once", async () => {
    let put = false;
    serve((method, url) => {
      if (method === "PUT" && url === "/api/staff/wargames/w1/") {
        put = true;
        return json({ ...stored("w1", 5), document: { ...W1.document, port: 8080 } });
      }
      if (url === "/api/staff/wargames/w1/range/") return json({ ...RANGE, state: "ready", outdated: put });
      return undefined;
    });
    const page = editor();
    await vi.waitFor(() => expect(page.container.textContent).toContain(t("staff.wargame.range.ready")));
    fireEvent.change(labelled(page.container, t("staff.wargame.port")), { target: { value: "8080" } });
    fireEvent.click(buttonsNamed(page.container, t("staff.save"))[0]!);
    await vi.waitFor(() => expect(page.container.textContent).toContain(t("staff.wargame.range.outdated")));
  });

  it("reads the check again after a save, so the check line names the version the save made", async () => {
    let put = false;
    serve((method, url) => {
      if (method === "PUT" && url === "/api/staff/wargames/w1/") {
        put = true;
        return json({ ...stored("w1", 5), version: { number: 2, saved: SAVED, author: "admin", check_state: "unchecked", check_result: null } });
      }
      if (url === "/api/staff/wargames/w1/check/") return json(put ? { ...CHECK, version: 2, check_state: "unchecked", state: null, lines: [] } : CHECK);
      return undefined;
    });
    const page = editor();
    await vi.waitFor(() => expect(page.container.textContent).toContain(t("staff.wargame.version", { number: 1 })));
    fireEvent.input(labelled(page.container, t("staff.wargame.name")), { target: { value: "Renamed wargame" } });
    fireEvent.click(buttonsNamed(page.container, t("staff.save"))[0]!);
    await vi.waitFor(() => expect(page.container.textContent).toContain(t("staff.wargame.version", { number: 2 })));
    expect(page.container.querySelector(".check-group")).toBeNull();
    expect(page.container.textContent).not.toContain(t("staff.wargame.check_state.failed"));
  });

  it("says a range that did not build was not built, not that it was returned", async () => {
    let opened = false;
    serve((method, url) => {
      if (url !== "/api/staff/wargames/w1/range/") return undefined;
      if (method === "POST") {
        opened = true;
        return json({ ...RANGE, state: "building" }, 201);
      }
      return json({ ...CLOSED, closed_reason: opened ? "range_build_failed" : "ended_by_operator" });
    });
    const page = editor();
    await vi.waitFor(() => expect(page.container.textContent).toContain(t("staff.wargame.range.closed")));
    const row = rowsOf(page.container)[0]!;
    fireEvent.click(buttonsNamed(row, t("staff.wargame.try"))[0]!);
    await vi.waitFor(() => expect(row.textContent).toContain(t("error.range_build_failed")));
    expect(page.container.textContent).toContain(t("staff.wargame.range.build_failed"));
    expect(page.container.textContent).not.toContain(t("staff.wargame.range.closed"));
    expect(page.container.textContent).not.toContain(t("error.allocation_closed"));
  });

  it("reads the range before it sends, so a range another tab returned is opened again rather than tried", async () => {
    let reads = 0;
    let reopened = false;
    const sent = serve((method, url) => {
      if (url === "/api/staff/wargames/w1/range/try/") return reopened ? undefined : json({ errors: [{ path: "range", code: "not_found" }] }, 404);
      if (url !== "/api/staff/wargames/w1/range/") return undefined;
      if (method === "POST") {
        reopened = true;
        return json({ ...RANGE, state: "ready" }, 201);
      }
      reads += 1;
      return json(reads === 1 || reopened ? { ...RANGE, state: "ready" } : CLOSED);
    });
    const page = editor();
    await vi.waitFor(() => expect(page.container.textContent).toContain(t("staff.wargame.range.ready")));
    const row = attackRow(page.container, "board-sqli-orderby-sqlmap");
    fireEvent.click(buttonsNamed(row, t("staff.wargame.try"))[0]!);
    await vi.waitFor(() => expect(row.textContent).toContain("SQL Injection Attack Detected via libinjection"), { timeout: 8000 });
    expect(row.textContent).not.toContain(t("error.not_found"));
    expect(ranges(sent)).toEqual(["POST /api/staff/wargames/w1/range/", "POST /api/staff/wargames/w1/range/try/"]);
  }, 15000);

  it("names a missing objective once under 목표, with nothing about the judge files the screen does not show", async () => {
    serve((method, url) => (method === "POST" && url === "/api/staff/wargames/"
      ? json({ errors: [{ path: "document.objectives", code: "required" }, { path: "document.judge_files", code: "required", params: { choices: ["reset", "check"] } }] }, 400)
      : undefined));
    const page = editor(null);
    await vi.waitFor(() => expect(page.container.textContent).toContain(t("staff.wargame.new_title")));
    fireEvent.input(labelled(page.container, t("staff.wargame.name")), { target: { value: "Shop" } });
    fireEvent.click(buttonsNamed(page.container, t("staff.save"))[0]!);
    await vi.waitFor(() => expect(page.container.textContent).toContain(t("staff.save_errors_title")));
    expect(page.container.textContent).not.toContain("reset, check");
    const objectives = panel(page.container, t("staff.wargame.tab.objectives"));
    expect([...objectives.querySelectorAll(".field-error")].map((note) => note.textContent)).toEqual([t("error.required")]);
    expect(page.container.querySelectorAll(".error-list li")).toHaveLength(1);
  });

  it("takes 0.5 typed into the coverage box one key at a time and saves it", async () => {
    const sent = serve();
    const page = editor();
    const box = () => labelled(page.container, t("staff.wargame.coverage"));
    await vi.waitFor(() => expect(box()).toBeTruthy());
    fireEvent.input(box(), { target: { value: "" } });
    const shown: string[] = [];
    for (const key of ["0", ".", "5"]) {
      fireEvent.input(box(), { target: { value: box().value + key } });
      shown.push(box().value);
    }
    expect(shown).toEqual(["0", "0.", "0.5"]);
    fireEvent.click(buttonsNamed(page.container, t("staff.save"))[0]!);
    await vi.waitFor(() => expect(sent.some((one) => one.method === "PUT")).toBe(true));
    const objectives = (sent.find((one) => one.method === "PUT")!.body as { document: { objectives: Array<{ judge: string; coverage?: number }> } }).document.objectives;
    expect(objectives.find((one) => one.judge === "values_all")!.coverage).toBe(0.5);
  });

  it("empties the number box when the judge changes, even after text that is no number", async () => {
    serve();
    const page = editor();
    const coverage = () => labelled(page.container, t("staff.wargame.coverage"));
    await vi.waitFor(() => expect(coverage()).toBeTruthy());
    const line = coverage().closest(".line-grid")!;
    fireEvent.input(coverage(), { target: { value: "x" } });
    fireEvent.change(line.querySelector("select")!, { target: { value: "values_any" } });
    expect(labelled(line, t("staff.wargame.min_matched")).value).toBe("");
  });

  it("shows a new row by its request line until it has a title, never by its key", async () => {
    serve();
    const page = editor();
    await vi.waitFor(() => expect(rowsOf(page.container).length).toBeGreaterThan(0));
    fireEvent.click(addUnder(page.container, t("staff.wargame.benign")));
    const added = rowsOf(page.container)[(W1.document.benign_requests as unknown[]).length]!;
    expect(added.querySelector("summary")!.textContent).toBe("GET /");
  });

  it("shows why a wargame in use cannot be deleted", async () => {
    serve((method, url) => (method === "DELETE" && url === "/api/staff/wargames/w1/" ? json({ errors: [{ path: "", code: "in_use" }] }, 409) : undefined));
    const page = render(<WargameEditor wargameId="w1" onSaved={() => undefined} onChanged={() => undefined} onDeleted={() => undefined} />);
    const editorActions = () => page.container.querySelector(".editor-actions") ?? page.container;
    await vi.waitFor(() => expect(buttonsNamed(editorActions(), t("staff.delete"))).toHaveLength(1));
    fireEvent.click(buttonsNamed(editorActions(), t("staff.delete"))[0]!);
    fireEvent.click(buttonsNamed(editorActions(), t("staff.delete_confirm"))[0]!);
    await vi.waitFor(() => expect(page.container.textContent).toContain(t("staff.wargame.in_use")));
  });
});

describe("wargame list", () => {
  it("names each wargame by number and name with its latest version's check and the version that passed", async () => {
    serve();
    const page = render(<WargameList at={{ wargame: "w1", tab: "site", problem: null }} version={0} actions={null} />);
    await vi.waitFor(() => expect(page.container.textContent).toContain("w1 First wargame"));
    const rows = [...page.container.querySelectorAll(".pick-row")].map((row) => row.textContent);
    expect(rows[0]).toBe(`w1 First wargame${t("staff.wargame.version", { number: 2 })} ${t("staff.wargame.check_state.failed")}${t("staff.wargame.passed_version", { number: 1 })}`);
    expect(rows[1]).toBe(`w2 Second wargame${t("staff.wargame.version", { number: 1 })}`);
  });
});

describe("the problem editor of a wargame", () => {
  const PROBLEM = { problem: { id: 12, revision: 1, wargame: "w1", side: "defence", title: "Round", summary: "", body: "", published: false }, round: { time_limit_s: 900, bot_steps: ["1"], missions: null }, start_posture: null };

  it("saves a draft of the wargame it is opened under before any version passed, and refuses to publish it by naming the wargame and its check", async () => {
    const saved = vi.fn();
    const sent = serve((method, url, body) => {
      if (method !== "POST" || url !== "/api/staff/problems/") return undefined;
      const { problem } = body as { problem: { published: boolean } };
      return problem.published ? json({ errors: [{ path: "problem.wargame", code: "wargame_not_checked", params: { choices: ["w1"] } }] }, 400)
        : json({ ...(body as object), problem: { ...problem, id: 40, revision: 1 } }, 201);
    });
    const page = render(<ProblemEditor wargameId="w2" problemId={null} onSaved={saved} onDeleted={() => undefined} />);
    await vi.waitFor(() => expect(page.container.textContent).toContain(t("staff.problem.new_title")));
    expect([...page.container.querySelectorAll(".field-label")].map((label) => label.textContent)).not.toContain(t("col.wargame"));
    fireEvent.input(labelled(page.container, t("staff.problem.title")), { target: { value: "New round" } });
    fireEvent.click(buttonsNamed(page.container, t("staff.publish"))[0]!);
    await vi.waitFor(() => expect(page.container.textContent).toContain(t("staff.problem.wargame_not_checked", { wargame: "w2 Second wargame" })));
    const check = [...page.container.querySelectorAll("a")].find((link) => link.textContent === t("staff.problem.open_check"));
    expect(check?.getAttribute("href")).toBe("/staff/wargames/w2?tab=check&problem=new");
    expect(page.container.textContent).not.toContain(t("staff.save_errors_title"));
    expect(saved).not.toHaveBeenCalled();
    fireEvent.click(buttonsNamed(page.container, t("staff.save"))[0]!);
    await vi.waitFor(() => expect(saved).toHaveBeenCalledWith(40));
    const asked = sent.filter((one) => one.method === "POST" && one.url === "/api/staff/problems/").map((one) => (one.body as { problem: { wargame: string; published: boolean } }).problem);
    expect(asked.map((one) => [one.wargame, one.published])).toEqual([["w2", true], ["w2", false]]);
  });

  it("says why a saved draft cannot be played before a version of its wargame passed, and where the check is", async () => {
    serve((method, url) => {
      if (url.startsWith("/api/staff/problems/12/")) return json({ ...PROBLEM, problem: { ...PROBLEM.problem, wargame: "w2" } });
      if (url === "/api/allocations/" && method === "POST") return json({ errors: [{ path: "wargame", code: "wargame_not_checked" }] }, 400);
      return undefined;
    });
    const page = render(<ProblemEditor wargameId="w2" problemId={12} onSaved={() => undefined} onDeleted={() => undefined} />);
    await vi.waitFor(() => expect(buttonsNamed(page.container, t("staff.problem.try_it"))).toHaveLength(1));
    fireEvent.click(buttonsNamed(page.container, t("staff.problem.try_it"))[0]!);
    await vi.waitFor(() => expect(page.container.textContent).toContain(t("staff.problem.wargame_not_checked", { wargame: "w2 Second wargame" })));
    expect([...page.container.querySelectorAll("a")].some((link) => link.getAttribute("href") === "/staff/wargames/w2?tab=check&problem=12")).toBe(true);
  });

  it("says a problem of another wargame is not there, so no save files it under the wrong one", async () => {
    serve((_method, url) => (url.startsWith("/api/staff/problems/12/") ? json(PROBLEM) : undefined));
    const page = render(<ProblemEditor wargameId="w2" problemId={12} onSaved={() => undefined} onDeleted={() => undefined} />);
    await vi.waitFor(() => expect(page.container.textContent).toContain(t("error.not_found")));
    expect(buttonsNamed(page.container, t("staff.save"))).toHaveLength(0);
  });

  it("plays a saved problem from its own range", async () => {
    serve((method, url) => {
      if (url.startsWith("/api/staff/problems/12/")) return json(PROBLEM);
      if (url === "/api/allocations/" && method === "POST") return json({ allocation: 77 }, 201);
      return undefined;
    });
    const page = render(<ProblemEditor wargameId="w1" problemId={12} onSaved={() => undefined} onDeleted={() => undefined} />);
    await vi.waitFor(() => expect(buttonsNamed(page.container, t("staff.problem.try_it"))).toHaveLength(1));
    fireEvent.click(buttonsNamed(page.container, t("staff.problem.try_it"))[0]!);
    await vi.waitFor(() => expect(location.pathname).toBe("/allocations/77"));
    expect(location.search).toBe("?problem=12&matchup=def_vs_bot");
  });

  it("plays from the open range of the problem's wargame instead of opening another", async () => {
    const sent = serve((method, url) => {
      if (url.startsWith("/api/staff/problems/12/")) return json(PROBLEM);
      if (url === "/api/allocations/" && method === "GET") return json([
        { allocation: 65, wargame: "w2", slot: 1, ready: true, objective_fallen: false, opened: SAVED, expires_at: "2099-01-01T00:00:00Z", closed: null, closed_reason: "" },
        { allocation: 66, wargame: "w1", slot: 2, ready: false, objective_fallen: false, opened: SAVED, expires_at: "2099-01-01T00:00:00Z", closed: null, closed_reason: "" },
      ]);
      if (url === "/api/allocations/" && method === "POST") return json({ allocation: 77 }, 201);
      return undefined;
    });
    const page = render(<ProblemEditor wargameId="w1" problemId={12} onSaved={() => undefined} onDeleted={() => undefined} />);
    await vi.waitFor(() => expect(buttonsNamed(page.container, t("staff.problem.try_it"))).toHaveLength(1));
    fireEvent.click(buttonsNamed(page.container, t("staff.problem.try_it"))[0]!);
    await vi.waitFor(() => expect(location.pathname).toBe("/allocations/66"));
    expect(location.search).toBe("?problem=12&matchup=def_vs_bot");
    expect(sent.some((one) => one.url === "/api/allocations/" && one.method === "POST")).toBe(false);
  });
});
