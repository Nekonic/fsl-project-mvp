import { act, fireEvent, render } from "@testing-library/preact";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { SessionContext } from "../../api/hooks";
import { matched, navigate, usePlace } from "../../router";
import { routes } from "../../routes";
import { t } from "../../strings";

const SAVED = "2026-12-20T00:00:00Z";
const W1 = "/staff/wargames/w1";

interface Sent { method: string; url: string; body: any }
interface Problem { id: number; wargame: string; title: string; published: boolean }

function json(body: unknown, status = 200): Response {
  return new Response(body === undefined ? null : JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

const refused = (status: number, ...errors: Array<{ path: string; code: string; params?: object }>) => json({ errors }, status);

function line(id: string, name: string) {
  return {
    id, name, lead: "", about: "", site: `${id}.range.example.org`, revision: 4, passed_version: 1, deleted: null, ready_ranges: 0, waf_files: [],
    version: { number: 1, saved: SAVED, author: "admin", check_state: "passed", check_result: null },
  };
}

const DOCUMENT = { image: "image-1", port: 80, ids_rules: "", judge_files: { reset: "", check: "" }, objectives: [], benign_requests: [], attack_requests: [], missions: [] };
const ROUND = { time_limit_s: 900, bot_steps: ["1"], missions: null };
const PROBLEMS: Problem[] = [
  { id: 11, wargame: "w1", title: "First round", published: true },
  { id: 12, wargame: "w1", title: "Second round", published: false },
  { id: 21, wargame: "w2", title: "Other round", published: true },
];

function serve(answers: (method: string, url: string, body: any) => Response | Promise<Response> | undefined = () => undefined, problems: Problem[] = PROBLEMS) {
  const sent: Sent[] = [];
  const second = line("w2", "Second");
  const lines = [line("w10", "Tenth"), { ...second, version: { ...second.version, number: 2, check_state: "failed" } }, line("w1", "First")];
  let held = [...problems];
  let ready = 0;
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    if (method !== "GET") sent.push({ method, url, body });
    const given = await answers(method, url, body);
    if (given) return given;
    if (url === "/api/staff/wargames/" && method === "POST") {
      lines.push(line("w3", body.wargame.name));
      return json({ ...line("w3", body.wargame.name), document: body.document }, 201);
    }
    if (url === "/api/staff/wargames/") return json(lines);
    if (url === "/api/staff/wargames/w1/ready-ranges/") ready = body.count;
    if (url === "/api/staff/wargames/w1/ready-ranges/" || url === "/api/staff/range/places/") return json({ slots: 4, in_use: 1, most_kept_ready: 3, kept_ready: ready, vcpus: ready * 4, ram_mb: ready * 8192 });
    const stored = lines.find((one) => url === `/api/staff/wargames/${one.id}/`);
    if (stored && method === "DELETE") return json(undefined, 204);
    if (stored) return json({ ...stored, document: DOCUMENT, ...(method === "PUT" ? { ...body.wargame, document: body.document, revision: 5 } : {}) });
    if (/^\/api\/staff\/wargames\/w\d+\/(range|check)\/$/.test(url)) return refused(404, { path: "", code: "not_found" });
    if (url === "/api/staff/range/" || url === "/api/staff/range/pool/") return json({ slots: [] });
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
    if (problem) return json({ problem: { ...problem, side: "defence", summary: "", body: "", revision: 1, ...(method === "PUT" ? { ...body.problem, revision: 2 } : {}) }, round: ROUND, start_posture: null });
    return json(url === "/api/bot-steps/" ? [{ id: "1" }] : []);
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
  visited = [address];
  return render(
    <SessionContext.Provider value={{ me: { user: "operator", approved: true, is_staff: true, must_change_password: false }, loading: false, reload: () => undefined, signedIn: () => undefined }}>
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

const at = () => location.pathname + location.search;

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

const texts = (root: Element, selector: string) => [...root.querySelectorAll(selector)].map((one) => one.textContent);
const shownTab = (root: Element) => root.querySelector(".tab[aria-current]")?.textContent;
const headButtons = (root: Element) => texts([...root.querySelectorAll(".editor-head")].filter((one) => !one.closest("[hidden]")).pop()!, "button");
const press = (root: Element, name: string) => fireEvent.click(buttonNamed(root, name));
const tab = (root: Element, name: string) => linkNamed(root, ".tabs", name);
const listed = (root: Element, name: string) => linkNamed(root, ".is-beside", name);
const wargameName = (root: Element) => field(root, t("staff.wargame.name"));
const problemTitle = (root: Element) => field(root, t("staff.problem.title"));
const type = (input: HTMLInputElement, value: string) => fireEvent.input(input, { target: { value } });
const written = (sent: Sent[]) => sent.map((one) => `${one.method} ${one.url}`);

async function wargameRead(root: Element, name = "First"): Promise<void> {
  await vi.waitFor(() => expect(wargameName(root).value).toBe(name));
  await vi.waitFor(() => expect(root.querySelector(".is-beside .pick-row") !== null).toBe(true));
}

async function problemRead(root: Element, title: string): Promise<void> {
  await vi.waitFor(() => expect(problemTitle(root).value).toBe(title));
  await vi.waitFor(() => expect(root.querySelector(".is-beside .pick-row") !== null).toBe(true));
}

function answering(...answers: boolean[]) {
  const asked = vi.fn((_question: string) => answers.shift() ?? false);
  vi.stubGlobal("confirm", asked);
  return asked;
}

beforeEach(() => {
  document.cookie = "cr_csrf=token";
  const push = history.pushState.bind(history);
  vi.spyOn(history, "pushState").mockImplementation((state, unused, url) => {
    push(state, unused, url);
    visited.push(at());
  });
});

describe("the staff area", () => {
  it.each([["/staff", "워게임"], [W1, "워게임"], ["/staff/users", "계정"], ["/staff/range", "range"]])("at %s marks %s in its menu of 3 pages, and 관리자 in the top menu", async (address, current) => {
    serve();
    const root = open(address);
    await vi.waitFor(() => expect(texts(root, ".side-menu a")).toEqual(["워게임", "계정", "range"]));
    expect(texts(root, ".side-menu [aria-current=page]")).toEqual([current]);
    expect(texts(root, ".topnav-links [aria-current=page]")).toEqual(["관리자"]);
  });

  it("lists the wargames by number, each with its last version, its problems in the order they were made, which are unpublished, and a way to add one", async () => {
    serve(undefined, [{ id: 33, wargame: "w1", title: "Second round", published: false }, ...PROBLEMS]);
    const root = open("/staff/wargames");
    await vi.waitFor(() => expect(root.querySelectorAll(".pick-group")).toHaveLength(3));
    const groups = [...root.querySelectorAll(".pick-group")];
    expect(groups.map((group) => texts(group, ".pick-title"))).toEqual([["w1 First", "First round", "Second round", "Second round"], ["w2 Second", "Other round"], ["w10 Tenth"]]);
    expect(groups.map((group) => texts(group, ".pick-sub"))).toEqual([["버전 1 통과"], ["버전 2 실패", "버전 1 통과"], ["버전 1 통과"]]);
    expect([listed(root, "First round").textContent, listed(root, "Second round").textContent]).toEqual(["First round", `Second round${t("staff.unpublished")}`]);
    expect(groups.map((group) => group.querySelector(".list-group a")?.getAttribute("href"))).toEqual(["w1", "w2", "w10"].map((id) => `/staff/wargames/${id}?tab=problems&problem=new`));
    expect(linkNamed(root, ".is-beside .pick-actions", t("staff.wargames.new")).getAttribute("href")).toBe("/staff/wargames/new");
  });

  it("sets how many ranges a wargame keeps ready, and says how many slots there are and what the kept ranges take", async () => {
    const sent = serve();
    const root = open("/staff/wargames");
    await vi.waitFor(() => expect(root.textContent).toContain(t("staff.ready.slots", { slots: 4, in_use: 1 })));
    const count = root.querySelector<HTMLInputElement>("input[aria-label=w1]")!;
    type(count, "2");
    press(count.closest("tr")!, t("staff.ready.apply"));
    await vi.waitFor(() => expect(root.textContent).toContain(t("staff.ready.size", { count: 2, vcpus: 8, ram: 16 })));
    expect(sent).toEqual([{ method: "PUT", url: "/api/staff/wargames/w1/ready-ranges/", body: { count: 2 } }]);
  });
});

describe("the address of a wargame's page", () => {
  it("opens each tab, and the first one for a tab there is not", async () => {
    serve();
    const root = open(W1);
    await wargameRead(root);
    const opened = ["site", "objectives", "requests", "ids", "missions", "check", "problems", "nothing"].map((name) => {
      act(() => navigate(`${W1}?tab=${name}`));
      return [shownTab(root), ...[...root.querySelectorAll(".tab-panel:not([hidden])")].map((panel) => panel.getAttribute("aria-label"))];
    });
    expect(opened).toEqual([...["사이트", "목표", "요청", "IDS 룰", "미션", "점검"].map((name) => [name, name]), ["문제"], ["사이트", "사이트"]]);
  });

  it("goes back through the tabs and problems that were opened", async () => {
    serve();
    const root = open(W1);
    await wargameRead(root);
    fireEvent.click(tab(root, "요청"));
    fireEvent.click(listed(root, "First round"));
    await problemRead(root, "First round");
    fireEvent.click(listed(root, "Second round"));
    await problemRead(root, "Second round");
    expect([at(), shownTab(root)]).toEqual([`${W1}?tab=problems&problem=12`, "문제"]);
    fireEvent.click(tab(root, "문제"));
    expect(at()).toBe(`${W1}?tab=problems&problem=12`);
    visited.splice(visited.lastIndexOf(at()) + 1);
    back();
    await problemRead(root, "First round");
    back();
    expect([at(), shownTab(root)]).toEqual([`${W1}?tab=requests`, "요청"]);
    back();
    expect([at(), shownTab(root)]).toEqual([W1, "사이트"]);
  });

  it.each([["w1", "First", "11", "First round"], ["w10", "Tenth", "new", ""]])("takes the 문제 tab of %s, where none is picked, to its first problem or a new one in one step", async (id, name, problem, title) => {
    serve();
    const root = open(`/staff/wargames/${id}`);
    await wargameRead(root, name);
    fireEvent.click(tab(root, "문제"));
    await problemRead(root, title);
    expect(at()).toBe(`/staff/wargames/${id}?tab=problems&problem=${problem}`);
    back();
    expect([at(), shownTab(root)]).toEqual([`/staff/wargames/${id}`, "사이트"]);
  });
});

describe("an import in the staff area", () => {
  const WARGAME_FILE = ".is-beside .pick-actions input[type=file]";
  const PROBLEM_FILE = ".is-beside .list-group input[type=file]";

  async function openImports(wargame: () => Response = () => json({ id: "w2" }, 201)) {
    serve((method, url) => {
      if (method === "POST" && url === "/api/staff/problems/import/") return json({ problem: { id: 12, wargame: "w1" } }, 201);
      return method === "POST" && url === "/api/staff/wargames/import/" ? wargame() : undefined;
    });
    const root = open(W1);
    await wargameRead(root);
    return root;
  }

  function pick(root: Element, scope: string, body: object): void {
    const input = root.querySelector(scope)!;
    Object.defineProperty(input, "files", { value: [new File([JSON.stringify(body)], "file.json", { type: "application/json" })], configurable: true });
    fireEvent.change(input);
  }

  it("says why it was refused, by the field's name, until the next attempt of either kind or a move", async () => {
    const root = await openImports(() => refused(400, { path: "document.objectives[0].key", code: "not_a_key" }));
    const refusal = () => root.querySelector(".notice-danger")?.textContent ?? "";
    pick(root, WARGAME_FILE, { problem: {} });
    await vi.waitFor(() => expect(refusal()).toContain(t("error.not_a_wargame_document")));
    pick(root, WARGAME_FILE, { document: {} });
    await vi.waitFor(() => expect(texts(root, ".error-list")).toEqual([`${t("staff.field.nth", { field: t("staff.wargame.objectives"), n: 1 })} ${t("error.not_a_key")}`]));
    pick(root, PROBLEM_FILE, { problem: {} });
    await problemRead(root, "Second round");
    expect(refusal()).toBe("");
    pick(root, WARGAME_FILE, { problem: {} });
    await vi.waitFor(() => expect(refusal()).not.toBe(""));
    fireEvent.click(tab(root, "점검"));
    await vi.waitFor(() => expect(refusal()).toBe(""));
  });

  it.each([
    ["problem", PROBLEM_FILE, { problem: {} }, `${W1}?tab=problems&problem=12`, "Second round"],
    ["wargame", WARGAME_FILE, { document: {} }, "/staff/wargames/w2", "w2 Second"],
  ])("of a %s opens it and says so until the staff member moves on", async (_what, scope, body, address, name) => {
    const root = await openImports();
    pick(root, scope, body);
    await vi.waitFor(() => expect(texts(root, ".editor-strip-ok")).toEqual([t("staff.imported")]));
    expect(at()).toBe(address);
    fireEvent.click(listed(root, "First round"));
    await problemRead(root, "First round");
    fireEvent.click(listed(root, name));
    await vi.waitFor(() => expect(at()).toBe(address));
    await vi.waitFor(() => expect(root.querySelector(".editor-head h2") !== null).toBe(true));
    expect(root.textContent).not.toContain(t("staff.imported"));
  });
});

describe("an unsaved edit in the staff area", () => {
  it("in one tab of a wargame stays while the others and its problems are looked at, and one save sends every tab with the revision that was read", async () => {
    const sent = serve();
    const asked = answering();
    const root = open(W1);
    await wargameRead(root);
    type(wargameName(root), "Renamed");
    fireEvent.click(tab(root, "IDS 룰"));
    fireEvent.input(root.querySelector(".editor-text")!, { target: { value: "alert http any any -> any any (sid:1;)" } });
    fireEvent.click(listed(root, "First round"));
    await problemRead(root, "First round");
    fireEvent.click(tab(root, "사이트"));
    expect(wargameName(root).value).toBe("Renamed");
    press(root, t("staff.save"));
    await vi.waitFor(() => expect(written(sent)).toEqual(["PUT /api/staff/wargames/w1/"]));
    expect([sent[0]!.body.base_revision, sent[0]!.body.wargame.name, sent[0]!.body.document.ids_rules]).toEqual([4, "Renamed", "alert http any any -> any any (sid:1;)"]);
    expect(asked).not.toHaveBeenCalled();
  });

  it("in a problem stays while the wargame's tabs are looked at, and is asked about before another problem, a new one or the wargame's row opens", async () => {
    serve();
    const asked = answering(false, false, false, true);
    const root = open(`${W1}?tab=problems&problem=11`);
    await problemRead(root, "First round");
    type(problemTitle(root), "Edited");
    fireEvent.click(tab(root, "점검"));
    expect(at()).toBe(`${W1}?tab=check&problem=11`);
    fireEvent.click(tab(root, "문제"));
    expect(asked).not.toHaveBeenCalled();
    fireEvent.click(listed(root, "w1 First"));
    fireEvent.click(root.querySelector(".is-beside .list-group a")!);
    fireEvent.click(listed(root, "Second round"));
    expect(asked.mock.calls).toEqual([[t("staff.unsaved")], [t("staff.unsaved")], [t("staff.unsaved")]]);
    expect([at(), problemTitle(root).value]).toEqual([`${W1}?tab=problems&problem=11`, "Edited"]);
    fireEvent.click(listed(root, "Second round"));
    await problemRead(root, "Second round");
    expect([asked.mock.calls.length, at()]).toEqual([4, `${W1}?tab=problems&problem=12`]);
  });

  it("is asked about once before another wargame or another page, also with both a wargame and its problem unsaved", async () => {
    serve();
    const asked = answering();
    const root = open(W1);
    await wargameRead(root);
    type(wargameName(root), "Renamed");
    fireEvent.click(listed(root, "First round"));
    await problemRead(root, "First round");
    fireEvent.click(listed(root, "w2 Second"));
    expect(asked).toHaveBeenCalledTimes(1);
    type(problemTitle(root), "Edited");
    fireEvent.click(linkNamed(root, ".side-menu", "계정"));
    expect(asked).toHaveBeenCalledTimes(2);
    expect([at(), wargameName(root).value, problemTitle(root).value]).toEqual([`${W1}?tab=problems&problem=11`, "Renamed", "Edited"]);
  });

  it("is asked about before back leaves it", async () => {
    serve();
    const root = open(`${W1}?tab=problems&problem=11`);
    await problemRead(root, "First round");
    fireEvent.click(listed(root, "Second round"));
    await problemRead(root, "Second round");
    type(problemTitle(root), "Edited");
    const asked = answering();
    back();
    expect(asked).toHaveBeenCalledTimes(1);
    expect([at(), problemTitle(root).value]).toEqual([`${W1}?tab=problems&problem=12`, "Edited"]);
  });

  it("is asked about once before 직접 해보기 opens a range, and No opens none", async () => {
    const sent = serve((method, url) => {
      if (method === "POST" && url === "/api/allocations/") return json({ allocation: 77 }, 201);
      return url === "/api/allocations/77/" ? refused(404, { path: "", code: "unknown_allocation" }) : undefined;
    });
    const root = open(W1);
    await wargameRead(root);
    type(wargameName(root), "Renamed");
    fireEvent.click(listed(root, "First round"));
    await problemRead(root, "First round");
    const asked = answering(false, true);
    press(root, t("staff.problem.try_it"));
    expect([asked.mock.calls.length, written(sent), at(), wargameName(root).value]).toEqual([1, [], `${W1}?tab=problems&problem=11`, "Renamed"]);
    press(root, t("staff.problem.try_it"));
    await vi.waitFor(() => expect(at()).toBe("/allocations/77?problem=11&matchup=def_vs_bot&defence=operator"));
    expect(asked).toHaveBeenCalledTimes(2);
  });

  it("typed while 직접 해보기 opens the range is asked about when it is open, and No stays with the edit", async () => {
    let answer: (response: Response) => void = () => undefined;
    serve((method, url) => (method === "POST" && url === "/api/allocations/" ? new Promise<Response>((resolve) => { answer = resolve; }) : undefined));
    const root = open(`${W1}?tab=problems&problem=11`);
    await problemRead(root, "First round");
    const asked = answering(false);
    press(root, t("staff.problem.try_it"));
    await vi.waitFor(() => expect(buttonNamed(root, t("staff.problem.try_it")).disabled).toBe(true));
    type(problemTitle(root), "Edited");
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(asked).not.toHaveBeenCalled();
    answer(json({ allocation: 77 }, 201));
    await vi.waitFor(() => expect(asked).toHaveBeenCalledTimes(1));
    expect([at(), problemTitle(root).value]).toEqual([`${W1}?tab=problems&problem=11`, "Edited"]);
  });

  it("in a problem is asked about once before its wargame is deleted, and No deletes nothing", async () => {
    const sent = serve();
    const root = open("/staff/wargames/w10?tab=problems&problem=new");
    await problemRead(root, "");
    type(problemTitle(root), "Third round");
    fireEvent.click(tab(root, "사이트"));
    const asked = answering(false, true);
    press(root, t("staff.delete"));
    expect(headButtons(root)).toEqual([t("staff.delete_confirm"), t("common.cancel")]);
    press(root, t("staff.delete_confirm"));
    expect([asked.mock.calls.length, written(sent), at(), problemTitle(root).value]).toEqual([1, [], "/staff/wargames/w10?problem=new", "Third round"]);
    press(root, t("staff.delete"));
    press(root, t("staff.delete_confirm"));
    await vi.waitFor(() => expect(at()).toBe("/staff/wargames"));
    expect([asked.mock.calls.length, written(sent)]).toEqual([2, ["DELETE /api/staff/wargames/w10/"]]);
  });

  it("is asked about once before 로그아웃, and No stays signed in", async () => {
    const sent = serve();
    const root = open(`${W1}?tab=problems&problem=11`);
    await problemRead(root, "First round");
    type(problemTitle(root), "Edited");
    const asked = answering(false, true);
    press(root, t("auth.sign_out"));
    expect([asked.mock.calls.length, written(sent), at(), problemTitle(root).value]).toEqual([1, [], `${W1}?tab=problems&problem=11`, "Edited"]);
    press(root, t("auth.sign_out"));
    await vi.waitFor(() => expect(root.querySelector(".side-menu") === null).toBe(true));
    expect([asked.mock.calls.length, written(sent)]).toEqual([2, ["POST /api/auth/logout/"]]);
  });

  it.each([
    ["problem", `${W1}?tab=problems&problem=11`, "/api/staff/problems/11/", t("staff.problem.title"), "First round", { problem: { ...PROBLEMS[0], title: "Theirs", side: "defence", summary: "", body: "", revision: 9 }, round: ROUND, start_posture: null }],
    ["wargame", W1, "/api/staff/wargames/w1/", t("staff.wargame.name"), "First", { ...line("w1", "Theirs"), revision: 9, document: DOCUMENT }],
  ])("in a %s someone else saved first is asked about before 새로고침 replaces it with theirs", async (_what, address, saving, label, was, theirs) => {
    let refusedOnce = false;
    serve((method, url) => {
      if (url !== saving) return undefined;
      if (method === "GET") return refusedOnce ? json(theirs) : undefined;
      refusedOnce = true;
      return refused(409, { path: "", code: "stale_revision", params: { current_revision: 9 } });
    });
    const root = open(address);
    await vi.waitFor(() => expect(field(root, label).value).toBe(was));
    type(field(root, label), "Edited");
    press(root, t("staff.save"));
    await vi.waitFor(() => buttonNamed(root, t("common.reload")));
    const asked = answering(false, true);
    press(root, t("common.reload"));
    expect([asked.mock.calls, field(root, label).value]).toEqual([[[t("staff.unsaved")]], "Edited"]);
    press(root, t("common.reload"));
    await vi.waitFor(() => expect(field(root, label).value).toBe("Theirs"));
  });
});

describe("saving and deleting on the wargame page", () => {
  it.each([
    ["problem", `${W1}?tab=problems&problem=11`, "/api/staff/problems/11/", t("staff.problem.title"), "First round"],
    ["wargame", W1, "/api/staff/wargames/w1/", t("staff.wargame.name"), "First"],
  ])("lets nobody type into a %s while its save is under way, since the answer replaces what is there", async (_what, address, saving, label, was) => {
    let answer: (() => void) | undefined;
    serve((method, url) => (method === "PUT" && url === saving ? new Promise<undefined>((resolve) => { answer = () => resolve(undefined); }) as never : undefined));
    const root = open(address);
    await vi.waitFor(() => expect(field(root, label).value).toBe(was));
    const held = () => field(root, label).closest("fieldset")!.disabled;
    type(field(root, label), "Edited");
    expect(held()).toBe(false);
    press(root, t("staff.save"));
    await vi.waitFor(() => expect(answer).toBeDefined());
    expect(held()).toBe(true);
    answer!();
    await vi.waitFor(() => expect(held()).toBe(false));
    expect(field(root, label).value).toBe("Edited");
  });

  it.each([
    [`${W1}?tab=problems&problem=11`, t("staff.problem.title"), "First round", "First round"],
    [W1, t("staff.wargame.name"), "First", "w1"],
  ])("does not call the stored one at %s new when its name is cleared", async (address, label, was, title) => {
    serve();
    const root = open(address);
    await vi.waitFor(() => expect(field(root, label).value).toBe(was));
    type(field(root, label), "");
    expect(texts(root, ".editor-head h2").pop()).toBe(title);
  });

  it("names each refused field, marks the tabs that hold them with their count, and opens a field's tab from the refusal", async () => {
    serve((method, url) => (method === "PUT" && url === "/api/staff/wargames/w1/" ? refused(400,
      { path: "document.objectives", code: "required" }, { path: "document.missions[0].name", code: "required" }, { path: "document.missions[1].name", code: "required" }) : undefined));
    const root = open(W1);
    await wargameRead(root);
    type(wargameName(root), "Renamed");
    press(root, t("staff.save"));
    await vi.waitFor(() => expect(root.querySelectorAll(".error-list li")).toHaveLength(3));
    expect(texts(root, ".tab").filter((text) => text?.includes("오류"))).toEqual(["목표오류 1개", "미션오류 2개"]);
    fireEvent.click(root.querySelectorAll(".error-list a")[1]!);
    expect(shownTab(root)).toBe("미션오류 2개");
    expect(wargameName(root).value).toBe("Renamed");
  });

  it("offers no 문제 tab before a new wargame is saved, then keeps the tab it was saved from and says it was saved", async () => {
    serve();
    const asked = answering();
    const root = open("/staff/wargames/new?tab=ids");
    await vi.waitFor(() => expect(texts(root, ".tab")).toEqual(["사이트", "목표", "요청", "IDS 룰", "미션", "점검"]));
    expect(texts(root, ".editor-head h2")).toEqual([t("staff.wargame.new_title")]);
    type(wargameName(root), "Shop");
    press(root, t("staff.save"));
    await vi.waitFor(() => expect(at()).toBe("/staff/wargames/w3?tab=ids"));
    await vi.waitFor(() => expect(listed(root, "w3 Shop").getAttribute("aria-current")).toBeTruthy());
    await vi.waitFor(() => expect(texts(root, ".editor-strip-ok")).toEqual([t("staff.saved")]));
    expect(asked).not.toHaveBeenCalled();
  });

  it("puts a saved new problem in the address and the list, and opens the first problem when it is deleted", async () => {
    const sent = serve();
    const asked = answering();
    const root = open(`${W1}?tab=problems&problem=new`);
    await problemRead(root, "");
    type(problemTitle(root), "Third round");
    press(root, t("staff.save"));
    await vi.waitFor(() => expect(at()).toBe(`${W1}?tab=problems&problem=40`));
    expect(sent[0]!.body.problem.wargame).toBe("w1");
    await vi.waitFor(() => expect(listed(root, "Third round").getAttribute("aria-current")).toBeTruthy());
    expect(texts(root, ".editor-strip-ok")).toEqual([t("staff.saved")]);
    press(root, t("staff.delete"));
    expect(headButtons(root)).toEqual([t("staff.delete_confirm"), t("common.cancel")]);
    press(root, t("staff.delete_confirm"));
    await vi.waitFor(() => expect(at()).toBe(`${W1}?tab=problems&problem=11`));
    await vi.waitFor(() => expect(root.textContent).not.toContain("Third round"));
    expect(asked).not.toHaveBeenCalled();
  });

  it.each([
    ["problem", `${W1}?tab=problems&problem=new`, "/api/staff/problems/", t("staff.problem.title"), `${W1}?tab=check&problem=40`],
    ["wargame", "/staff/wargames/new?tab=site", "/api/staff/wargames/", t("staff.wargame.name"), "/staff/wargames/w3?tab=check"],
  ])("stays on the tab the staff member opened while a new %s was being saved", async (_what, address, saving, label, saved) => {
    let answer: (() => void) | undefined;
    serve((method, url) => (method === "POST" && url === saving ? new Promise<undefined>((resolve) => { answer = () => resolve(undefined); }) as never : undefined));
    const root = open(address);
    await vi.waitFor(() => expect(field(root, label).value).toBe(""));
    type(field(root, label), "Third");
    press(root, t("staff.save"));
    await vi.waitFor(() => expect(answer).toBeDefined());
    fireEvent.click(tab(root, "점검"));
    answer!();
    await vi.waitFor(() => expect(at()).toBe(saved));
    expect(shownTab(root)).toBe("점검");
  });
});
