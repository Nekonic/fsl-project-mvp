import { act, fireEvent, render } from "@testing-library/preact";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { matched, navigate, usePlace } from "../../router";
import { routes } from "../../routes";
import { t, tFor } from "../../strings";
import { button, field, press, type } from "../../testing/page";
import { json, refusal, serve, type Served } from "../../testing/serve";
import { sayOn } from "../../testing/fakeEventSource";
import { SignedIn } from "../../testing/signedIn";

const SAVED = "2026-12-20T00:00:00Z";
const W1 = "/staff/wargames/w1";

interface Problem { id: number; wargame: string; title: string; published: boolean }

function line(id: string, name: string, version = {}, passed_version: number | null = 1) {
  return {
    id, name, lead: "", about: "", site: `${id}.range.example.org`, revision: 4, passed_version, deleted: null, ready_ranges: 0, waf_files: [],
    version: { number: 1, saved: SAVED, author: "admin", check_state: "passed", check_result: null, ...version },
  };
}

const DOCUMENT = { image: "image-1", port: 80, ids_rules: "", judge_files: { reset: "", check: "" }, objectives: [], benign_requests: [], attack_requests: [], missions: [] };
const ROUND = { time_limit_s: 900, bot_steps: ["1"], missions: null };
const PROBLEMS: Problem[] = [
  { id: 11, wargame: "w1", title: "First round", published: true },
  { id: 12, wargame: "w1", title: "Second round", published: false },
  { id: 21, wargame: "w2", title: "Other round", published: true },
];

function served(answers: (method: string, url: string) => Response | Promise<Response> | undefined = () => undefined, problems: Problem[] = PROBLEMS) {
  const lines = [line("w1", "First"), line("w2", "Second"), line("w10", "Tenth")];
  let held = [...problems];
  let ready = 0;
  return serve({}, "", async (sent, call) => {
    const [method, url] = call.split(" ") as [string, string];
    const body = sent as any;
    const given = await answers(method, url);
    if (given) return given;
    if (url === "/api/staff/wargames/" && method === "POST") {
      lines.push(line("w3", body.wargame.name));
      return json({ ...line("w3", body.wargame.name), document: body.document }, 201);
    }
    if (url === "/api/staff/wargames/") return json(lines);
    if (url === "/api/staff/wargames/w1/ready-ranges/") ready = body.count;
    if (url === "/api/staff/wargames/w1/ready-ranges/") return json({ slots: 4, in_use: 1, most_kept_ready: 3, kept_ready: ready, vcpus: ready * 4, ram_mb: ready * 8192 });
    lines.find((one) => one.id === "w1")!.ready_ranges = ready;
    const stored = lines.find((one) => url === `/api/staff/wargames/${one.id}/`);
    if (stored && method === "DELETE") return json(undefined, 204);
    if (stored) return json({ ...stored, document: DOCUMENT, ...(method === "PUT" ? { ...body.wargame, document: body.document, revision: 5 } : {}) });
    if (/^\/api\/staff\/wargames\/w\d+\/(range|check)\/$/.test(url)) return refusal(404, "not_found");
    if (url === "/api/staff/range/" || url === "/api/staff/range/pool/") return json({ slots: [] });
    if (url === "/api/staff/range/fabric/") return json({ clean: true, present: [], created: [] });
    if (url === "/api/staff/problems/" && method === "POST") {
      held = [...held, { id: 40, wargame: body.problem.wargame, title: body.problem.title, published: false }];
      return json({ ...body, problem: { ...body.problem, id: 40, revision: 1 } }, 201);
    }
    if (url === "/api/staff/problems/") return json(held.map((one) => ({ ...one, revision: 1, updated: SAVED })));
    const problem = held.find((one) => url === `/api/staff/problems/${one.id}/`);
    if (problem && method === "DELETE") {
      held = held.filter((one) => one !== problem);
      return json(undefined, 204);
    }
    if (problem) return json({ problem: { ...problem, summary: "", body: "", revision: 1, ...(method === "PUT" ? { ...body.problem, revision: 2 } : {}) }, round: ROUND, start_posture: null });
    return json(url === "/api/bot-steps/" ? [{ id: "1" }] : []);
  });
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
  return render(<SignedIn user="operator" staff><Routed /></SignedIn>).container;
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

const texts = (root: Element, selector: string) => [...root.querySelectorAll(selector)].map((one) => one.textContent);
const shownTab = (root: Element) => root.querySelector(".tab[aria-current]")?.textContent;
const headButtons = (root: Element) => texts([...root.querySelectorAll(".editor-head")].filter((one) => !one.closest("[hidden]")).pop()!, "button");
const tab = (root: Element, name: string) => linkNamed(root, ".tabs", name);
const listed = (root: Element, name: string) => linkNamed(root, ".is-beside", name);
const wargameName = (root: Element) => field(root, t("staff.wargame.name"));
const problemTitle = (root: Element) => field(root, t("staff.problem.title"));
const written = ({ called }: Served) => called.filter((call) => !call.startsWith("GET"));
const bodies = ({ calls }: Served) => calls.map(({ body }) => body as any).filter(Boolean);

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
  const push = history.pushState.bind(history);
  vi.spyOn(history, "pushState").mockImplementation((state, unused, url) => {
    push(state, unused, url);
    visited.push(at());
  });
});

describe("the staff area", () => {
  it.each([["/staff", "워게임"], [W1, "워게임"], ["/staff/users", "계정"], ["/staff/range", "range"]])("at %s marks %s in its menu of 3 pages, and 관리자 in the top menu", async (address, current) => {
    served();
    const root = open(address);
    await vi.waitFor(() => expect(texts(root, ".side-menu a")).toEqual(["워게임", "계정", "range"]));
    expect(texts(root, ".side-menu [aria-current=page]")).toEqual([current]);
    expect(texts(root, ".topnav-links [aria-current=page]")).toEqual(["관리자"]);
  });

  it("lists the wargames by number, each with its last version and check, the version that passed when that is another, its problems in the order they were made, which are unpublished, and a way to add one", async () => {
    const lines = [line("w10", "Tenth", { check_state: "unchecked", check_result: { state: "running" } }), line("w2", "Second", { number: 2, check_state: "failed" }), line("w3", "Third", { check_state: "unchecked" }, null), line("w1", "First")];
    served((_method, url) => (url === "/api/staff/wargames/" ? json(lines) : undefined), [{ id: 33, wargame: "w1", title: "Second round", published: false }, ...PROBLEMS]);
    const root = open("/staff/wargames");
    await vi.waitFor(() => expect(root.querySelectorAll(".pick-group")).toHaveLength(4));
    const groups = [...root.querySelectorAll(".pick-group")];
    expect(groups.map((group) => texts(group, ".pick-title"))).toEqual([["w1 First", "First round", "Second round", "Second round"], ["w2 Second", "Other round"], ["w3 Third"], ["w10 Tenth"]]);
    const [version, state] = [(number: number) => t("staff.wargame.version", { number }), (name: string) => tFor("staff.wargame.check_state", name)];
    expect(groups.map((group) => texts(group, ".pick-sub"))).toEqual([
      [`${version(1)} ${state("passed")}`], [`${version(2)} ${state("failed")}`, t("staff.wargame.passed_version", { number: 1 })], [version(1)], [`${version(1)} ${state("running")}`],
    ]);
    expect([listed(root, "First round").textContent, listed(root, "Second round").textContent]).toEqual(["First round", `Second round${t("staff.unpublished")}`]);
    expect(groups.map((group) => group.querySelector(".list-group a")?.getAttribute("href"))).toEqual(["w1", "w2", "w3", "w10"].map((id) => `/staff/wargames/${id}?tab=problems&problem=new`));
    expect(linkNamed(root, ".is-beside .pick-actions", t("staff.wargames.new")).getAttribute("href")).toBe("/staff/wargames/quick");
  });

  it("shows a check started elsewhere, its end and the problem it published in the open list, with nothing pressed", async () => {
    const made = line("w3", "Wiki", { check_state: "" });
    const checking = line("w3", "Wiki", { check_state: "", check_result: { state: "running" } });
    const passed = line("w3", "Wiki", { check_result: { state: "passed" } });
    let over = false;
    let begun = false;
    served((method, url) => {
      if (method !== "GET") return undefined;
      if (url === "/api/staff/wargames/") return json([over ? passed : begun ? checking : made]);
      if (url === "/api/staff/problems/") return json(over ? [{ id: 40, wargame: "w3", title: "Wiki round", published: true, revision: 1, updated: SAVED }] : []);
      return undefined;
    });
    const root = open("/staff/wargames");
    await vi.waitFor(() => expect(root.querySelector(".pick-row")?.textContent).toContain("버전 1"));
    expect(root.querySelector(".pick-row")?.textContent).not.toContain("점검 중");
    begun = true;
    sayOn("/api/staff/range/stream/", { settled: false });
    await vi.waitFor(() => expect(root.querySelector(".pick-row")?.textContent).toContain("버전 1 점검 중"));
    over = true;
    sayOn("/api/staff/range/stream/", { settled: false });
    await vi.waitFor(() => expect(root.querySelector(".pick-row")?.textContent).toContain("버전 1 통과"));
    expect(root.textContent).toContain("Wiki round");
  });

  it("sets how many ranges a wargame keeps ready", async () => {
    const sent = served();
    const root = open("/staff/wargames");
    await vi.waitFor(() => expect(root.querySelector("input[aria-label=w1]") !== null).toBe(true));
    const count = root.querySelector<HTMLInputElement>("input[aria-label=w1]")!;
    type(count, "2");
    press(count.closest("tr")!, t("staff.ready.apply"));
    await vi.waitFor(() => expect(button(count.closest("tr")!, t("staff.ready.apply")).disabled).toBe(true));
    expect([written(sent), bodies(sent), count.value]).toEqual([["PUT /api/staff/wargames/w1/ready-ranges/"], [{ count: 2 }], "2"]);
  });
});

describe("the address of a wargame's page", () => {
  it("opens each tab, and the first one for a tab there is not", async () => {
    served();
    const root = open(W1);
    await wargameRead(root);
    const opened = ["site", "objectives", "requests", "ids", "missions", "check", "problems", "nothing"].map((name) => {
      act(() => navigate(`${W1}?tab=${name}`));
      return [shownTab(root), ...[...root.querySelectorAll(".tab-panel:not([hidden])")].map((panel) => panel.getAttribute("aria-label"))];
    });
    expect(opened).toEqual([...["사이트", "목표", "요청", "IDS 룰", "미션", "점검"].map((name) => [name, name]), ["문제"], ["사이트", "사이트"]]);
  });

  it("goes back through the tabs and problems that were opened", async () => {
    served();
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
    served();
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
    served((method, url) => {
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
    const root = await openImports(() => refusal(400, "not_a_key", "document.objectives[0].key"));
    const said = () => root.querySelector(".notice-danger")?.textContent ?? "";
    pick(root, WARGAME_FILE, { problem: {} });
    await vi.waitFor(() => expect(said()).toContain(t("error.not_a_wargame_document")));
    pick(root, WARGAME_FILE, { document: {} });
    await vi.waitFor(() => expect(texts(root, ".error-list")).toEqual([`${t("staff.field.nth", { field: t("staff.wargame.objectives"), n: 1 })} ${t("error.not_a_key")}`]));
    pick(root, PROBLEM_FILE, { problem: {} });
    await problemRead(root, "Second round");
    expect(said()).toBe("");
    pick(root, WARGAME_FILE, { problem: {} });
    await vi.waitFor(() => expect(said()).not.toBe(""));
    fireEvent.click(tab(root, "점검"));
    await vi.waitFor(() => expect(said()).toBe(""));
  });

  it("of a problem puts it in the wargame whose row was pressed, whichever wargame the file names", async () => {
    const sent = served((method, url) => (method === "POST" && url === "/api/staff/problems/import/" ? json({ problem: { id: 21, wargame: "w2" } }, 201) : undefined));
    const root = open(W1);
    await wargameRead(root);
    const row = listed(root, "Other round").closest(".pick-group")!;
    pick(row, ".list-group input[type=file]", { problem: { wargame: "w1", title: "Copied" }, round: ROUND });
    await problemRead(root, "Other round");
    expect(bodies(sent)).toEqual([{ problem: { wargame: "w2", title: "Copied" }, round: ROUND }]);
    expect(at()).toBe("/staff/wargames/w2?tab=problems&problem=21");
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
  it("in one tab of a wargame stays while the others and its problems are looked at, and one save sends every tab", async () => {
    const sent = served();
    const asked = answering();
    const root = open(W1);
    await wargameRead(root);
    type(wargameName(root), "Renamed");
    fireEvent.click(tab(root, "IDS 룰"));
    type(root.querySelector(".editor-text")!, "alert http any any -> any any (sid:1;)");
    fireEvent.click(listed(root, "First round"));
    await problemRead(root, "First round");
    fireEvent.click(tab(root, "사이트"));
    expect(wargameName(root).value).toBe("Renamed");
    press(root, t("staff.save"));
    await vi.waitFor(() => expect(written(sent)).toEqual(["PUT /api/staff/wargames/w1/"]));
    const [body] = bodies(sent);
    expect([body.wargame.name, body.document.ids_rules]).toEqual(["Renamed", "alert http any any -> any any (sid:1;)"]);
    expect(asked).not.toHaveBeenCalled();
  });

  it("in a problem stays while the wargame's tabs are looked at, and is asked about before another problem, a new one or the wargame's row opens", async () => {
    served();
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
    served();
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
    served();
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
    const sent = served((method, url) => {
      if (method === "POST" && url === "/api/allocations/") return json({ allocation: 77 }, 201);
      return url === "/api/allocations/77/" ? refusal(404, "unknown_allocation") : undefined;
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
    served((method, url) => (method === "POST" && url === "/api/allocations/" ? new Promise<Response>((resolve) => { answer = resolve; }) : undefined));
    const root = open(`${W1}?tab=problems&problem=11`);
    await problemRead(root, "First round");
    const asked = answering(false);
    press(root, t("staff.problem.try_it"));
    await vi.waitFor(() => expect(button(root, t("staff.problem.try_it")).disabled).toBe(true));
    type(problemTitle(root), "Edited");
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(asked).not.toHaveBeenCalled();
    answer(json({ allocation: 77 }, 201));
    await vi.waitFor(() => expect(asked).toHaveBeenCalledTimes(1));
    expect([at(), problemTitle(root).value]).toEqual([`${W1}?tab=problems&problem=11`, "Edited"]);
  });

  it("in a problem is asked about once before its wargame is deleted, and No deletes nothing", async () => {
    const sent = served();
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
    const sent = served();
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
    ["problem", `${W1}?tab=problems&problem=11`, "/api/staff/problems/11/", t("staff.problem.title"), "First round", { problem: { ...PROBLEMS[0], title: "Theirs", summary: "", body: "", revision: 9 }, round: ROUND, start_posture: null }],
    ["wargame", W1, "/api/staff/wargames/w1/", t("staff.wargame.name"), "First", { ...line("w1", "Theirs"), revision: 9, document: DOCUMENT }],
  ])("in a %s someone else saved first is asked about before 새로고침 replaces it with theirs", async (_what, address, saving, label, was, theirs) => {
    let refusedOnce = false;
    served((method, url) => {
      if (url !== saving) return undefined;
      if (method === "GET") return refusedOnce ? json(theirs) : undefined;
      refusedOnce = true;
      return refusal(409, "stale_revision", "", { current_revision: 9 });
    });
    const root = open(address);
    await vi.waitFor(() => expect(field(root, label).value).toBe(was));
    type(field(root, label), "Edited");
    press(root, t("staff.save"));
    await vi.waitFor(() => button(root, t("common.reload")));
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
    served((method, url) => (method === "PUT" && url === saving ? new Promise<undefined>((resolve) => { answer = () => resolve(undefined); }) as never : undefined));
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
    served();
    const root = open(address);
    await vi.waitFor(() => expect(field(root, label).value).toBe(was));
    type(field(root, label), "");
    expect(texts(root, ".editor-head h2").pop()).toBe(title);
  });

  it("offers no 문제 tab before a new wargame is saved, then keeps the tab it was saved from and says it was saved", async () => {
    served();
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
    const sent = served();
    const asked = answering();
    const root = open(`${W1}?tab=problems&problem=new`);
    await problemRead(root, "");
    type(problemTitle(root), "Third round");
    press(root, t("staff.save"));
    await vi.waitFor(() => expect(at()).toBe(`${W1}?tab=problems&problem=40`));
    expect(bodies(sent)[0].problem.wargame).toBe("w1");
    await vi.waitFor(() => expect(listed(root, "Third round").getAttribute("aria-current")).toBeTruthy());
    await vi.waitFor(() => expect(texts(root, ".editor-strip-ok")).toEqual([t("staff.saved")]));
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
    served((method, url) => (method === "POST" && url === saving ? new Promise<undefined>((resolve) => { answer = () => resolve(undefined); }) as never : undefined));
    const root = open(address);
    await vi.waitFor(() => expect(field(root, label).value).toBe(""));
    type(field(root, label), "Third");
    press(root, t("staff.save"));
    await vi.waitFor(() => expect(answer).toBeDefined());
    fireEvent.click(tab(root, "점검"));
    answer!();
    await vi.waitFor(() => expect([at(), shownTab(root)]).toEqual([saved, "점검"]));
  });
});
