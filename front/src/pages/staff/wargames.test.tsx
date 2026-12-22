import { act, cleanup, fireEvent, render } from "@testing-library/preact";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { SessionContext } from "../../api/hooks";
import { matched, navigate, usePlace } from "../../router";
import { routes } from "../../routes";
import { t } from "../../strings";

const me = { user: "operator", approved: true, is_staff: true, must_change_password: false, opens: ["pvp", "def_vs_bot", "atk_vs_bot"] };
const SAVED = "2026-12-20T00:00:00Z";
const W1 = "/staff/wargames/w1";

interface Sent { method: string; url: string; body: any }
interface Problem { id: number; wargame: string; title: string; published: boolean }

function json(body: unknown, status = 200): Response {
  return new Response(body === undefined ? null : JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function line(id: string, name: string) {
  return {
    id, name, lead: "", about: "", site: `${id}.range.example.org`, revision: 4, passed_version: 1, deleted: null, ready_ranges: 0, waf_files: [],
    version: { number: 1, saved: SAVED, author: "admin", check_state: "passed", check_result: null },
  };
}

const DOCUMENT = { image: "image-1", port: 80, ids_rules: "", judge_files: { reset: "", check: "" }, objectives: [], benign_requests: [], attack_requests: [], missions: [] };
const PROBLEMS: Problem[] = [
  { id: 11, wargame: "w1", title: "First round", published: true },
  { id: 12, wargame: "w1", title: "Second round", published: false },
  { id: 21, wargame: "w2", title: "Other round", published: true },
];

function serve(problems: Problem[] = PROBLEMS, answers: (method: string, url: string, body: any) => Response | Promise<Response> | undefined = () => undefined) {
  const sent: Sent[] = [];
  const lines = [line("w10", "Tenth"), line("w2", "Second"), line("w1", "First")];
  let held = [...problems];
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    sent.push({ method, url, body });
    const given = answers(method, url, body);
    if (given) return given;
    if (url === "/api/staff/wargames/" && method === "POST") {
      lines.push(line("w3", body.wargame.name));
      return json({ ...line("w3", body.wargame.name), document: body.document }, 201);
    }
    if (url.startsWith("/api/staff/wargames/?") || url === "/api/staff/wargames/") return json(lines);
    const wargame = /^\/api\/staff\/wargames\/(w\d+)\/$/.exec(url)?.[1];
    const stored = lines.find((one) => one.id === wargame);
    if (stored) return json({ ...stored, document: DOCUMENT, ...(method === "PUT" ? { ...body.wargame, document: body.document, revision: 5 } : {}) });
    if (/^\/api\/staff\/wargames\/w\d+\/(range|check)\/$/.test(url)) return json({ errors: [{ path: "", code: "not_found" }] }, 404);
    if (url === "/api/staff/range/places/") return json({ slots: 4, in_use: 0, most_kept_ready: 4, kept_ready: 0, vcpus: 0, ram_mb: 0 });
    if (url === "/api/staff/range/") return json({ slots: [] });
    if (url === "/api/staff/range/pool/") return json({ slots: [] });
    if (url === "/api/staff/range/fabric/") return json({ clean: true, present: [], created: [] });
    if (url === "/api/staff/problems/" && method === "POST") {
      held = [...held, { id: 40, wargame: body.problem.wargame, title: body.problem.title, published: false }];
      return json({ ...body, problem: { ...body.problem, id: 40, revision: 1 } }, 201);
    }
    if (url === "/api/staff/problems/") return json(held.map((one) => ({ ...one, side: "defence", revision: 1, updated: SAVED })));
    const problem = held.find((one) => url === `/api/staff/problems/${one.id}/`);
    if (problem && method === "DELETE") {
      held = held.filter((one) => one !== problem);
      return json(undefined, 204);
    }
    if (problem) return json({ problem: { ...problem, side: "defence", summary: "", body: "", revision: 1, ...(method === "PUT" ? { ...body.problem, revision: 2 } : {}) }, round: { time_limit_s: 900, bot_steps: ["1"], missions: null }, start_posture: null });
    if (url === "/api/bot-steps/") return json([{ id: "1" }]);
    return json([]);
  }));
  return sent;
}

function Routed() {
  const place = usePlace();
  for (const route of routes) {
    const params = matched(route.path, place.path);
    if (params) return <route.page params={params} />;
  }
  return null;
}

function open(address: string) {
  history.replaceState(null, "", address);
  window.dispatchEvent(new PopStateEvent("popstate"));
  return render(
    <SessionContext.Provider value={{ me, loading: false, reload: () => undefined, signedIn: () => undefined }}>
      <Routed />
    </SessionContext.Provider>,
  ).container;
}

let visited: string[] = [];

function back(): void {
  visited.pop();
  act(() => {
    history.replaceState(null, "", visited[visited.length - 1]!);
    window.dispatchEvent(new PopStateEvent("popstate"));
  });
}

function at(): string {
  return location.pathname + location.search;
}

function linkNamed(root: Element, scope: string, name: string): HTMLAnchorElement {
  const found = [...root.querySelectorAll<HTMLAnchorElement>(`${scope} a`)].find((link) => link.querySelector(".pick-title")?.textContent === name || link.textContent === name);
  if (!found) throw new Error(`no link ${name} in ${scope}`);
  return found;
}

function buttonNamed(root: Element, name: string): HTMLButtonElement {
  const found = [...root.querySelectorAll("button")].find((button) => button.textContent === name && !button.closest("[hidden]"));
  if (!found) throw new Error(`no button ${name}`);
  return found;
}

function field(root: Element, label: string): HTMLInputElement {
  const found = [...root.querySelectorAll("label.field")].find((one) => one.querySelector(".field-label")?.textContent === label)?.querySelector("input, textarea");
  if (!found) throw new Error(`no field ${label}`);
  return found as HTMLInputElement;
}

function actionsOf(root: Element): string[] {
  return [...root.querySelectorAll(".pick-actions > :not(input)")].map((one) => one.textContent ?? "");
}

function shownTab(root: Element): string | null | undefined {
  return root.querySelector(".tab[aria-current]")?.textContent;
}

const tab = (root: Element, name: string) => linkNamed(root, ".tabs", name);
const listed = (root: Element, name: string) => linkNamed(root, ".is-beside", name);
const wargameName = (root: Element) => field(root, t("staff.wargame.name"));
const problemTitle = (root: Element) => field(root, t("staff.problem.title"));
const type = (input: HTMLInputElement, value: string) => fireEvent.input(input, { target: { value } });

async function wargameRead(root: Element, name = "First"): Promise<void> {
  await vi.waitFor(() => expect(wargameName(root).value).toBe(name));
  await vi.waitFor(() => expect(root.querySelector(".is-beside .pick-row")).not.toBeNull());
}

async function problemRead(root: Element, title: string): Promise<void> {
  await vi.waitFor(() => expect(problemTitle(root).value).toBe(title));
}

function answering(...answers: boolean[]) {
  const asked = vi.fn((_question: string) => answers.shift() ?? false);
  vi.stubGlobal("confirm", asked);
  return asked;
}

beforeEach(() => {
  visited = [];
  document.cookie = "cr_csrf=token";
  const push = history.pushState.bind(history);
  vi.spyOn(history, "pushState").mockImplementation((state, unused, url) => {
    push(state, unused, url);
    visited.push(at());
  });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  history.replaceState(null, "", "/");
});

describe("the staff area's left menu", () => {
  it.each([
    ["/staff", "워게임"], ["/staff/wargames", "워게임"], [W1, "워게임"], ["/staff/users", "계정"], ["/staff/range", "range"],
  ])("at %s lists the 3 pages, marks %s, and the top menu marks 관리자", async (address, current) => {
    serve();
    const root = open(address);
    await vi.waitFor(() => expect(root.querySelector(".side-menu")).not.toBeNull());
    expect([...root.querySelectorAll(".side-menu a")].map((link) => link.textContent)).toEqual(["워게임", "계정", "range"]);
    expect([...root.querySelectorAll(".side-menu [aria-current=page]")].map((link) => link.textContent)).toEqual([current]);
    expect([...root.querySelectorAll(".topnav-links [aria-current=page]")].map((link) => link.textContent)).toEqual(["관리자"]);
    expect([...root.querySelectorAll(".topnav-links a, .topnav-links button")].map((link) => link.textContent)).toEqual(["기록", "접속 설정", "관리자", "비밀번호 변경", "로그아웃"]);
  });
});

describe("the wargame list on the left", () => {
  it("lists the wargames in number order, each with its problems, their published state and a button that adds one", async () => {
    serve();
    const root = open("/staff/wargames");
    await vi.waitFor(() => expect(root.querySelectorAll(".pick-group")).toHaveLength(3));
    const groups = [...root.querySelectorAll(".pick-group")];
    expect(groups.map((group) => [...group.querySelectorAll(".pick-title")].map((title) => title.textContent)))
      .toEqual([["w1 First", "First round", "Second round"], ["w2 Second", "Other round"], ["w10 Tenth"]]);
    expect(listed(root, "First round").textContent).toBe("First round");
    expect(listed(root, "Second round").textContent).toBe(`Second round${t("staff.unpublished")}`);
    expect(groups.map((group) => group.querySelector(".list-group a")?.getAttribute("href")))
      .toEqual(["w1", "w2", "w10"].map((id) => `/staff/wargames/${id}?tab=problems&problem=new`));
    expect(actionsOf(root)).toEqual([t("staff.import"), t("staff.wargames.new")]);
    expect(root.textContent).toContain(t("staff.ready.title"));
  });

  it("lists every problem in the order they were made, also one titled like a test's and unpublished ones that share a title", async () => {
    serve([{ id: 34, wargame: "w1", title: "Live check", published: false }, { id: 33, wargame: "w1", title: "Second round", published: false }, ...PROBLEMS]);
    const root = open("/staff/wargames");
    await vi.waitFor(() => expect(root.querySelectorAll(".pick-group")).toHaveLength(3));
    expect([...root.querySelector(".pick-group")!.querySelectorAll(".pick-title")].map((title) => title.textContent))
      .toEqual(["w1 First", "First round", "Second round", "Second round", "Live check"]);
  });

  it("opens a picked problem on its wargame's 문제 tab, which a second press of the tab leaves open", async () => {
    serve();
    const root = open("/staff");
    await vi.waitFor(() => expect(root.querySelector(".is-beside .pick-row")).not.toBeNull());
    fireEvent.click(listed(root, "Second round"));
    expect(at()).toBe(`${W1}?tab=problems&problem=12`);
    await problemRead(root, "Second round");
    expect(shownTab(root)).toBe("문제");
    fireEvent.click(tab(root, "문제"));
    expect(at()).toBe(`${W1}?tab=problems&problem=12`);
    expect(actionsOf(root.querySelector(".is-beside")!)).toEqual([t("col.wargame"), t("staff.import"), t("staff.wargames.new")]);
  });

  it.each([
    ["w1", "First", "11", "First round"], ["w10", "Tenth", "new", ""],
  ])("opens %s's first problem, or a new one, when its 문제 tab is pressed with none picked, and back is one step", async (id, name, problem, title) => {
    serve();
    const root = open(`/staff/wargames/${id}`);
    visited.push(at());
    await wargameRead(root, name);
    fireEvent.click(tab(root, "문제"));
    await vi.waitFor(() => expect(at()).toBe(`/staff/wargames/${id}?tab=problems&problem=${problem}`));
    await problemRead(root, title);
    expect(root.querySelectorAll(".pick-actions")).toHaveLength(1);
    back();
    expect([at(), shownTab(root)]).toEqual([`/staff/wargames/${id}`, "사이트"]);
  });
});

describe("an import in the staff area", () => {
  const WARGAME_FILE = ".is-beside .pick-actions input[type=file]";
  const PROBLEM_FILE = ".is-beside .list-group input[type=file]";
  const refusal = (root: Element) => root.querySelector(".notice-danger")?.textContent ?? "";

  async function pick(root: Element, scope: string, body: object): Promise<void> {
    await vi.waitFor(() => expect(root.querySelector(scope)).not.toBeNull());
    const input = root.querySelector(scope)!;
    Object.defineProperty(input, "files", { value: [new File([JSON.stringify(body)], "file.json", { type: "application/json" })], configurable: true });
    fireEvent.change(input);
  }

  function importServer() {
    return serve(PROBLEMS, (method, url) => {
      if (method !== "POST") return undefined;
      if (url === "/api/staff/problems/import/") return json({ problem: { id: 12, wargame: "w1" } }, 201);
      return url === "/api/staff/wargames/import/" ? json({ id: "w2" }, 201) : undefined;
    });
  }

  it("drops its refusal on the next attempt of either kind and on a move", async () => {
    importServer();
    const root = open(W1);
    await wargameRead(root);
    await pick(root, WARGAME_FILE, { problem: {} });
    await vi.waitFor(() => expect(refusal(root)).toContain(t("error.not_a_wargame_document")));
    await pick(root, PROBLEM_FILE, { problem: {} });
    await problemRead(root, "Second round");
    expect(refusal(root)).toBe("");
    await pick(root, WARGAME_FILE, { problem: {} });
    await vi.waitFor(() => expect(refusal(root)).not.toBe(""));
    fireEvent.click(tab(root, "점검"));
    await vi.waitFor(() => expect(refusal(root)).toBe(""));
  });

  it.each([
    ["problem", PROBLEM_FILE, { problem: {} }, `${W1}?tab=problems&problem=12`],
    ["wargame", WARGAME_FILE, { document: {} }, "/staff/wargames/w2"],
  ])("of a %s opens it and says 가져왔습니다. until the staff member moves on", async (_what, scope, body, address) => {
    importServer();
    const root = open(W1);
    await wargameRead(root);
    await pick(root, scope, body);
    await vi.waitFor(() => expect(root.querySelector(".editor-strip-ok")?.textContent).toBe(t("staff.imported")));
    expect(at()).toBe(address);
    fireEvent.click(listed(root, "First round"));
    await problemRead(root, "First round");
    fireEvent.click(listed(root, address.includes("problem") ? "Second round" : "w2 Second"));
    await vi.waitFor(() => expect(at()).toBe(address));
    await vi.waitFor(() => expect(root.querySelector(".editor-head h2")).not.toBeNull());
    expect(root.textContent).not.toContain(t("staff.imported"));
  });
});

describe("an unsaved edit in the staff area", () => {
  it("made in one tab is still there after looking at another, and one save sends every tab with the revision that was read", async () => {
    const sent = serve();
    const asked = answering();
    const root = open(W1);
    await wargameRead(root);
    type(wargameName(root), "Renamed");
    fireEvent.click(tab(root, "IDS 룰"));
    expect(shownTab(root)).toBe("IDS 룰");
    fireEvent.input(root.querySelector(".editor-text")!, { target: { value: "alert http any any -> any any (sid:1;)" } });
    fireEvent.click(tab(root, "사이트"));
    expect(wargameName(root).value).toBe("Renamed");
    fireEvent.click(tab(root, "점검"));
    expect(asked).not.toHaveBeenCalled();
    fireEvent.click(buttonNamed(root, t("staff.save")));
    await vi.waitFor(() => expect(sent.filter((one) => one.method === "PUT")).toHaveLength(1));
    const saved = sent.find((one) => one.method === "PUT")!.body;
    expect([saved.base_revision, saved.wargame.name, saved.document.ids_rules]).toEqual([4, "Renamed", "alert http any any -> any any (sid:1;)"]);
  });

  it("in a problem asks before another problem opens, stays on No and goes on Yes", async () => {
    serve();
    const asked = answering(false, true);
    const root = open(`${W1}?tab=problems&problem=11`);
    await problemRead(root, "First round");
    await vi.waitFor(() => expect(root.querySelector(".is-beside .pick-row")).not.toBeNull());
    type(problemTitle(root), "Edited");
    fireEvent.click(listed(root, "Second round"));
    expect(asked.mock.calls).toEqual([[t("staff.unsaved")]]);
    expect(at()).toBe(`${W1}?tab=problems&problem=11`);
    expect(problemTitle(root).value).toBe("Edited");
    fireEvent.click(listed(root, "Second round"));
    expect(asked).toHaveBeenCalledTimes(2);
    expect(at()).toBe(`${W1}?tab=problems&problem=12`);
    await problemRead(root, "Second round");
  });

  it("in a problem asks before a new problem and before the wargame's own row open", async () => {
    serve();
    const asked = answering();
    const root = open(`${W1}?tab=problems&problem=11`);
    await problemRead(root, "First round");
    await vi.waitFor(() => expect(root.querySelector(".is-beside .pick-row")).not.toBeNull());
    type(problemTitle(root), "Edited");
    fireEvent.click(root.querySelector(".is-beside .list-group a")!);
    fireEvent.click(listed(root, "w1 First"));
    expect(asked).toHaveBeenCalledTimes(2);
    expect(at()).toBe(`${W1}?tab=problems&problem=11`);
    expect(problemTitle(root).value).toBe("Edited");
  });

  it("in a problem is kept without a question while the wargame's own tabs are looked at", async () => {
    serve();
    const asked = answering();
    const root = open(`${W1}?tab=problems&problem=11`);
    await problemRead(root, "First round");
    type(problemTitle(root), "Edited");
    fireEvent.click(tab(root, "점검"));
    expect(at()).toBe(`${W1}?tab=check&problem=11`);
    fireEvent.click(tab(root, "문제"));
    expect(at()).toBe(`${W1}?tab=problems&problem=11`);
    expect(problemTitle(root).value).toBe("Edited");
    expect(asked).not.toHaveBeenCalled();
  });

  it("in a wargame is kept while its problems are opened, and is asked about once before another wargame or page, even with a problem unsaved too", async () => {
    serve();
    const asked = answering();
    const root = open(W1);
    await wargameRead(root);
    type(wargameName(root), "Renamed");
    fireEvent.click(listed(root, "First round"));
    await problemRead(root, "First round");
    expect(asked).not.toHaveBeenCalled();
    expect(wargameName(root).value).toBe("Renamed");
    fireEvent.click(listed(root, "w2 Second"));
    expect(asked).toHaveBeenCalledTimes(1);
    type(problemTitle(root), "Edited");
    fireEvent.click(linkNamed(root, ".side-menu", "계정"));
    expect(asked).toHaveBeenCalledTimes(2);
    expect(at()).toBe(`${W1}?tab=problems&problem=11`);
    expect([wargameName(root).value, problemTitle(root).value]).toEqual(["Renamed", "Edited"]);
  });
});

describe("an unsaved edit and a request that leaves or replaces it", () => {
  const written = (sent: Sent[]) => sent.filter((one) => one.method !== "GET").map((one) => `${one.method} ${one.url}`);

  it("is asked about before 직접 해보기 opens a range, once, and No opens none", async () => {
    const sent = serve(PROBLEMS, (method, url) => {
      if (method === "POST" && url === "/api/allocations/") return json({ allocation: 77 }, 201);
      return url === "/api/allocations/77/" ? json({ errors: [{ path: "", code: "unknown_allocation" }] }, 404) : undefined;
    });
    const root = open(W1);
    await wargameRead(root);
    type(wargameName(root), "Renamed");
    fireEvent.click(listed(root, "First round"));
    await problemRead(root, "First round");
    const asked = answering(false, true);
    fireEvent.click(buttonNamed(root, t("staff.problem.try_it")));
    expect(asked).toHaveBeenCalledTimes(1);
    expect(written(sent)).toEqual([]);
    expect([at(), wargameName(root).value]).toEqual([`${W1}?tab=problems&problem=11`, "Renamed"]);
    fireEvent.click(buttonNamed(root, t("staff.problem.try_it")));
    await vi.waitFor(() => expect(at()).toBe("/allocations/77?problem=11&matchup=def_vs_bot&defence=operator"));
    expect(asked).toHaveBeenCalledTimes(2);
  });

  it("is asked about when it was typed while 직접 해보기 was opening the range, and No stays with the edit", async () => {
    let answered: (response: Response) => void = () => undefined;
    serve(PROBLEMS, (method, url) => {
      if (method === "POST" && url === "/api/allocations/") return new Promise<Response>((done) => { answered = done; });
      return undefined;
    });
    const root = open(W1);
    await wargameRead(root);
    fireEvent.click(listed(root, "First round"));
    await problemRead(root, "First round");
    const asked = answering(false);
    fireEvent.click(buttonNamed(root, t("staff.problem.try_it")));
    expect(asked).not.toHaveBeenCalled();
    await vi.waitFor(() => expect(buttonNamed(root, t("staff.problem.try_it")).disabled).toBe(true));
    type(problemTitle(root), "Edited");
    await new Promise((done) => setTimeout(done, 20));
    answered(json({ allocation: 77 }, 201));
    await vi.waitFor(() => expect(asked).toHaveBeenCalledTimes(1));
    expect([at(), problemTitle(root).value]).toEqual([`${W1}?tab=problems&problem=11`, "Edited"]);
  });

  it("is asked about before the wargame of an unsaved problem is deleted, once, and No deletes nothing", async () => {
    const sent = serve(PROBLEMS, (method, url) => (method === "DELETE" && url === "/api/staff/wargames/w10/" ? json(undefined, 204) : undefined));
    const root = open("/staff/wargames/w10?tab=problems&problem=new");
    await vi.waitFor(() => expect(problemTitle(root).value).toBe(""));
    type(problemTitle(root), "Third round");
    fireEvent.click(tab(root, "사이트"));
    const asked = answering(false, true);
    const deleting = () => {
      fireEvent.click(buttonNamed(root, t("staff.delete")));
      fireEvent.click(buttonNamed(root, t("staff.delete_confirm")));
    };
    deleting();
    expect(asked).toHaveBeenCalledTimes(1);
    expect(written(sent)).toEqual([]);
    expect([at(), problemTitle(root).value]).toEqual(["/staff/wargames/w10?problem=new", "Third round"]);
    deleting();
    await vi.waitFor(() => expect(at()).toBe("/staff/wargames"));
    expect(asked).toHaveBeenCalledTimes(2);
  });

  it("is asked about before 로그아웃 signs out, once, and No stays signed in", async () => {
    const sent = serve();
    const root = open(`${W1}?tab=problems&problem=11`);
    await problemRead(root, "First round");
    type(problemTitle(root), "Edited");
    const asked = answering(false, true);
    fireEvent.click(buttonNamed(root, t("auth.sign_out")));
    expect(asked).toHaveBeenCalledTimes(1);
    expect(written(sent)).toEqual([]);
    expect([at(), problemTitle(root).value]).toEqual([`${W1}?tab=problems&problem=11`, "Edited"]);
    fireEvent.click(buttonNamed(root, t("auth.sign_out")));
    await vi.waitFor(() => expect(root.querySelector(".side-menu")).toBeNull());
    expect(asked).toHaveBeenCalledTimes(2);
    expect(written(sent)).toEqual(["POST /api/auth/logout/"]);
  });

  it.each([
    ["problem", `${W1}?tab=problems&problem=11`, "/api/staff/problems/11/", t("staff.problem.title"), "First round"],
    ["wargame", W1, "/api/staff/wargames/w1/", t("staff.wargame.name"), "First"],
  ])("in a %s someone else saved first is asked about before 새로고침 drops it", async (_what, address, saving, label, was) => {
    serve(PROBLEMS, (method, url) => (method === "PUT" && url === saving ? json({ errors: [{ path: "", code: "stale_revision", params: { current_revision: 9 } }] }, 409) : undefined));
    const root = open(address);
    await vi.waitFor(() => expect(field(root, label).value).toBe(was));
    type(field(root, label), "Edited");
    fireEvent.click(buttonNamed(root, t("staff.save")));
    await vi.waitFor(() => expect(buttonNamed(root, t("common.reload"))).toBeTruthy());
    const asked = answering(false, true);
    fireEvent.click(buttonNamed(root, t("common.reload")));
    expect(asked).toHaveBeenCalledWith(t("staff.unsaved"));
    expect(field(root, label).value).toBe("Edited");
    fireEvent.click(buttonNamed(root, t("common.reload")));
    await vi.waitFor(() => expect([...root.querySelectorAll("button")].some((button) => button.textContent === t("common.reload"))).toBe(false));
    expect(asked).toHaveBeenCalledTimes(2);
  });

  it.each([
    ["problem", `${W1}?tab=problems&problem=11`, "/api/staff/problems/11/", t("staff.problem.title"), "First round"],
    ["new problem", `${W1}?tab=problems&problem=new`, "/api/staff/problems/", t("staff.problem.title"), ""],
    ["wargame", W1, "/api/staff/wargames/w1/", t("staff.wargame.name"), "First"],
  ])("cannot be typed into a %s while its save is under way, since the answer replaces what is there", async (_what, address, saving, label, was) => {
    serve();
    const serving = globalThis.fetch;
    let answer: (() => void) | undefined;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (init?.method !== undefined && init.method !== "GET" && String(input) === saving) await new Promise<void>((done) => { answer = done; });
      return serving(input, init);
    }));
    const root = open(address);
    await vi.waitFor(() => expect(field(root, label).value).toBe(was));
    const held = () => field(root, label).closest("fieldset")!.disabled;
    type(field(root, label), "Edited");
    expect(held()).toBe(false);
    fireEvent.click(buttonNamed(root, t("staff.save")));
    await vi.waitFor(() => expect(answer).toBeDefined());
    expect(held()).toBe(true);
    answer!();
    await vi.waitFor(() => expect(held()).toBe(false));
    expect(field(root, label).value).toBe("Edited");
  });
});

describe("the head of an opened wargame or problem", () => {
  const head = (root: Element) => [...root.querySelectorAll(".editor-head")].filter((one) => !one.closest("[hidden]")).pop()!;

  it.each([
    [`${W1}?tab=problems&problem=11`, t("staff.problem.title"), "First round", "First round"],
    [`${W1}?tab=problems&problem=new`, t("staff.problem.title"), "", t("staff.problem.new_title")],
    [W1, t("staff.wargame.name"), "First", "w1"],
    ["/staff/wargames/new", t("staff.wargame.name"), "", t("staff.wargame.new_title")],
  ])("at %s with its name cleared does not call a stored one new", async (address, label, was, title) => {
    serve();
    const root = open(address);
    await vi.waitFor(() => expect(field(root, label).value).toBe(was));
    type(field(root, label), "Named");
    type(field(root, label), "");
    expect(head(root).querySelector("h2")!.textContent).toBe(title);
  });

  it.each([`${W1}?tab=problems&problem=11`, W1])("at %s holds only the answers to 삭제 while it asks", async (address) => {
    serve();
    const root = open(address);
    await vi.waitFor(() => expect(buttonNamed(root, t("staff.delete"))).toBeTruthy());
    const buttons = () => [...head(root).querySelectorAll("button")].map((button) => button.textContent);
    const before = buttons();
    fireEvent.click(buttonNamed(root, t("staff.delete")));
    expect(buttons()).toEqual([t("staff.delete_confirm"), t("common.cancel")]);
    fireEvent.click(buttonNamed(root, t("common.cancel")));
    expect(buttons()).toEqual(before);
  });
});

describe("the address of the wargame page", () => {
  it.each([
    [W1, "사이트"], [`${W1}?tab=objectives`, "목표"], [`${W1}?tab=requests`, "요청"], [`${W1}?tab=ids`, "IDS 룰"], [`${W1}?tab=missions`, "미션"],
    [`${W1}?tab=check`, "점검"], [`${W1}?tab=problems`, "문제"], [`${W1}?tab=nothing`, "사이트"],
  ])("%s opens the %s tab", async (address, name) => {
    serve();
    const root = open(address);
    await wargameRead(root);
    expect(shownTab(root)).toBe(name);
    expect([...root.querySelectorAll(".tab-panel:not([hidden])")].map((panel) => panel.getAttribute("aria-label"))).toEqual(name === "문제" ? [] : [name]);
  });

  it("opens the picked problem again on a reload", async () => {
    serve();
    const root = open(`${W1}?tab=problems&problem=12`);
    await problemRead(root, "Second round");
    expect(shownTab(root)).toBe("문제");
  });

  it("goes back through the tabs and problems that were opened", async () => {
    serve();
    const root = open(W1);
    visited.push(at());
    await wargameRead(root);
    fireEvent.click(tab(root, "요청"));
    fireEvent.click(listed(root, "First round"));
    await problemRead(root, "First round");
    fireEvent.click(listed(root, "Second round"));
    await problemRead(root, "Second round");
    back();
    await problemRead(root, "First round");
    back();
    expect([at(), shownTab(root)]).toEqual([`${W1}?tab=requests`, "요청"]);
    back();
    expect([at(), shownTab(root)]).toEqual([W1, "사이트"]);
  });

  it("asks before back leaves an edited problem for the one before it", async () => {
    serve();
    const root = open(`${W1}?tab=problems&problem=11`);
    visited.push(at());
    await problemRead(root, "First round");
    act(() => navigate(`${W1}?tab=problems&problem=12`));
    await problemRead(root, "Second round");
    type(problemTitle(root), "Edited");
    const asked = answering();
    back();
    expect(asked).toHaveBeenCalledTimes(1);
    expect(at()).toBe(`${W1}?tab=problems&problem=12`);
    expect(problemTitle(root).value).toBe("Edited");
  });
});

describe("saving and deleting on the wargame page", () => {
  it("names each refused field, marks the tabs that hold them with their count, and opens a field's tab from the refusal", async () => {
    serve(PROBLEMS, (method, url) => (method === "PUT" && url === "/api/staff/wargames/w1/" ? json({ errors: [
      { path: "document.objectives", code: "required" }, { path: "document.missions[0].name", code: "required" }, { path: "document.missions[1].name", code: "required" },
    ] }, 400) : undefined));
    const root = open(W1);
    await wargameRead(root);
    type(wargameName(root), "Renamed");
    fireEvent.click(buttonNamed(root, t("staff.save")));
    await vi.waitFor(() => expect(root.querySelectorAll(".error-list li")).toHaveLength(3));
    const marked = () => [...root.querySelectorAll(".tab")].map((one) => one.textContent).filter((text) => text?.includes("오류"));
    expect(marked()).toEqual(["목표오류 1개", "미션오류 2개"]);
    fireEvent.click(root.querySelectorAll(".error-list a")[1]!);
    expect(root.querySelector(".tab[aria-current]")!.textContent).toBe("미션오류 2개");
    expect(wargameName(root).value).toBe("Renamed");
  });

  it("offers no 문제 tab before a new wargame is saved, then keeps the tab it was saved from and says it was saved", async () => {
    serve();
    const asked = answering();
    const root = open("/staff/wargames/new?tab=ids");
    await vi.waitFor(() => expect(root.querySelector(".tab")).not.toBeNull());
    expect([...root.querySelectorAll(".tab")].map((one) => one.textContent)).toEqual(["사이트", "목표", "요청", "IDS 룰", "미션", "점검"]);
    type(wargameName(root), "Shop");
    fireEvent.click(buttonNamed(root, t("staff.save")));
    await vi.waitFor(() => expect(at()).toBe("/staff/wargames/w3?tab=ids"));
    await vi.waitFor(() => expect(listed(root, "w3 Shop").getAttribute("aria-current")).toBeTruthy());
    await vi.waitFor(() => expect(root.querySelector(".editor-strip-ok")?.textContent).toBe(t("staff.saved")));
    expect(asked).not.toHaveBeenCalled();
  });

  it("puts a saved new problem in the address and the list and says it was saved, and opens the first problem when it is deleted", async () => {
    const sent = serve();
    const asked = answering();
    const root = open(`${W1}?tab=problems&problem=new`);
    await vi.waitFor(() => expect(problemTitle(root).value).toBe(""));
    type(problemTitle(root), "Third round");
    fireEvent.click(buttonNamed(root, t("staff.save")));
    await vi.waitFor(() => expect(at()).toBe(`${W1}?tab=problems&problem=40`));
    expect(sent.find((one) => one.method === "POST" && one.url === "/api/staff/problems/")!.body.problem.wargame).toBe("w1");
    await vi.waitFor(() => expect(listed(root, "Third round").getAttribute("aria-current")).toBeTruthy());
    await problemRead(root, "Third round");
    expect(root.querySelector(".editor-strip-ok")?.textContent).toBe(t("staff.saved"));
    fireEvent.click(buttonNamed(root, t("staff.delete")));
    fireEvent.click(buttonNamed(root, t("staff.delete_confirm")));
    await vi.waitFor(() => expect(at()).toBe(`${W1}?tab=problems&problem=11`));
    await vi.waitFor(() => expect(root.textContent).not.toContain("Third round"));
    expect(asked).not.toHaveBeenCalled();
  });

  it("stays where the staff member went while a new problem was being saved", async () => {
    let answer: (() => void) | undefined;
    serve();
    const serving = globalThis.fetch;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (init?.method === "POST" && String(input) === "/api/staff/problems/") await new Promise<void>((done) => { answer = done; });
      return serving(input, init);
    }));
    const root = open(`${W1}?tab=problems&problem=new`);
    await vi.waitFor(() => expect(problemTitle(root).value).toBe(""));
    type(problemTitle(root), "Third round");
    fireEvent.click(buttonNamed(root, t("staff.save")));
    await vi.waitFor(() => expect(answer).toBeDefined());
    fireEvent.click(tab(root, "점검"));
    answer!();
    await vi.waitFor(() => expect(at()).toBe(`${W1}?tab=check&problem=40`));
    expect(shownTab(root)).toBe("점검");
  });
});
