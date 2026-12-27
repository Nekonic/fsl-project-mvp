import { act, fireEvent, render, waitFor } from "@testing-library/preact";
import { describe, expect, it, vi } from "vitest";
import { moveTo } from "../../router";
import { t, tFor } from "../../strings";
import { allocationStream, FakeEventSource, sayOn } from "../../testing/fakeEventSource";
import { button, buttons, downloads, field, press, settled, type } from "../../testing/page";
import { bodiesOf, json, refusal, serve, type Answer } from "../../testing/serve";
import type { WargameBody, WargameDocument } from "./wargameDocument";
import { WargameEditor } from "./WargameEditor";

type Stored = Record<string, unknown> & { revision: number };
type Saved = WargameBody & { base_revision: number; document: WargameDocument };

const AT = "2026-12-09T22:51:23Z";
const DOCUMENT = {
  image: "img-1", port: 80, judge_files: ["reset"], ids_rules: 'alert http any any -> any any (msg:"own"; sid:1;)\n',
  objectives: [{ key: "some", name: "Some accounts", judge: "values_any", min_matched: 1 }, { key: "all", name: "All accounts", judge: "values_all", coverage: 1 }],
  benign_requests: [{ name: "benign-1", title: "Front page", request: { method: "GET", path: "/" } }],
  attack_requests: [
    { name: "attack-1", title: "Search", expect: "SQL", request: { method: "GET", path: "/search/", params: { q: "' OR 1=1--" } }, objectives: ["some"] },
    { name: "attack-2", title: "Dump", expect: "SQL", tool: "sqlmap", args: ["-u", "{target}/"], objectives: ["some", "all"] },
  ],
  missions: [{ key: "step-1", name: "Visit", check: "request /" }],
};
const STORED = {
  id: "w1", name: "First", lead: "Django", about: "A board", site: "w1.range.example.org", revision: 4, passed_version: 1, ready_ranges: 0, document: DOCUMENT,
  version: { number: 1, saved: AT, author: "admin", check_state: "passed", check_result: null },
};
const READY = { wargame: "w1", version: 1, allocation: 1488, outdated: false, state: "ready", site: "https://w1.range.example.org", opened: AT, expires_at: "2099-01-01T00:00:00Z", closed: null, closed_reason: "" };
const BUILDING = { ...READY, state: "building" };
const CLOSED = { ...READY, state: "closed", closed: AT, closed_reason: "ended_by_operator" };
const LIBINJECTION = { engine: "waf", rule: "942100", signature: "SQL Injection Attack Detected via libinjection", count: 1 };
const ANOMALY = { engine: "waf", rule: "949110", signature: "Inbound Anomaly Score Exceeded", count: 2 };
const CHECK = { wargame: "w1", version: 1, check_state: "failed", state: "failed", allocation: 9, started: AT, finished: AT, lines: [] as object[] };
const RUNNING = { ...CHECK, state: "running", check_state: "unchecked" };
const ANSWER = { kind: "benign", version: 1, marker: "try-1", status: 200, body: "", truncated: false, answered: true, lost: [], alerts: [LIBINJECTION, ANOMALY], alerts_waited_seconds: 5.6, already_lost: [], judge_error: "" };
const MOVED = { ready: false, closed: false, settled: false };
const TRY = "POST range/try/";

async function opened(answers: Record<string, Answer> = {}, given: { stored?: Stored; range?: object | null; check?: object | null } = {}, onChanged = vi.fn()) {
  const world = { stored: STORED as Stored, range: null as object | null, check: CHECK as object | null, ...given };
  const served = serve({
    "GET ": () => json(world.stored),
    "PUT ": (body) => {
      const { wargame, document } = body as Saved;
      world.stored = { ...world.stored, ...wargame, document, revision: world.stored.revision + 1 };
      return json(world.stored);
    },
    "GET /api/staff/wargames/": () => json([STORED]),
    "GET /api/staff/images/": () => json([{ id: "img-2", name: "shop" }]),
    "GET /api/staff/problems/": () => json([]),
    "GET range/": () => (world.range ? json(world.range) : refusal(404, "not_found", "range")),
    "DELETE range/": () => {
      world.range = CLOSED;
      return new Response(null, { status: 204 });
    },
    [TRY]: () => json(ANSWER),
    "GET check/": () => (world.check ? json(world.check) : refusal(404, "not_found")),
    ...answers,
  }, "/api/staff/wargames/w1/");
  const { container: root, unmount } = render(<WargameEditor wargameId="w1" onSaved={() => undefined} onChanged={onChanged} onDeleted={() => undefined} />);
  await waitFor(() => expect(root.querySelector("fieldset")).not.toBeNull());
  const saved = () => bodiesOf<Saved>(served, "PUT ");
  return {
    root, unmount, world, served, onChanged,
    name: field(root, t("staff.wargame.name")),
    rows: () => [...root.querySelectorAll(".entry-row")],
    save: async () => {
      const before = saved().length;
      press(root, t("staff.save"));
      await waitFor(() => expect(saved()).toHaveLength(before + 1));
      await waitFor(() => expect(root.querySelector("fieldset")!.disabled).toBe(false));
      await settled();
      return saved().at(-1)!;
    },
  };
}

function choose(control: Element, value: string): void {
  fireEvent.change(control, { target: { value } });
}

function panel(root: Element, tab: string): Element {
  return root.querySelector(`.tab-panel[aria-label="${tFor("staff.wargame.tab", tab)}"]`)!;
}

const fold = (root: Element) => root.querySelector<HTMLDetailsElement>(".editor-fold")!;

async function unfold(root: Element): Promise<void> {
  fold(root).open = true;
  fireEvent(fold(root), new Event("toggle"));
  await waitFor(() => button(root, t("staff.export")));
}

describe("the boxes of the wargame editor", () => {
  it("each stand under a label of their own that is seen, and an objective says what its judge compares", async () => {
    const { root } = await opened();
    const unlabelled = [...root.querySelectorAll(".tab-panel :is(input, select, textarea)")].filter((box) =>
      !box.closest("label.field")?.querySelector(".field-label")?.textContent && !box.closest("label.check")?.textContent
      && !(box.matches(".editor-text") && box.closest(".editor-group")?.querySelector(":scope > .label")?.textContent));
    expect(unlabelled.map((box) => box.outerHTML)).toEqual([]);
    expect(panel(root, "objectives").textContent).toContain(t("staff.wargame.judge_note.values_all", { percent: 100 }));
  });
});

describe("a stored wargame", () => {
  it("shows its few fields, with 삭제 and 저장, and folds the tabs and 내보내기 away", async () => {
    const { root } = await opened();
    expect([...root.querySelectorAll(".editor-card > .fields > .editor-section .field-label")].map((label) => label.textContent)).toEqual(["이름", "설명"]);
    const head = () => [...root.querySelectorAll(".editor-head button")].map((one) => one.textContent);
    expect([head(), fold(root).open, fold(root).querySelector("summary")!.textContent, fold(root).querySelectorAll(".tab").length]).toEqual([["삭제", "저장"], false, "고급 설정", 6]);
    await unfold(root);
    expect(head()).toEqual(["내보내기", "삭제", "저장"]);
  });

  it("says before it is deleted how many problems go with it", async () => {
    const problem = (id: number, wargame: string) => ({ id, wargame, title: "Round", published: true, revision: 1, updated: AT });
    const { root, served } = await opened({ "GET /api/staff/problems/": () => json([problem(1, "w1"), problem(2, "w2"), problem(3, "w1")]), "DELETE ": () => json(undefined, 204) });
    const warning = t("staff.wargame.delete_problems", { count: 2 });
    expect(root.textContent).not.toContain(warning);
    press(root, t("staff.delete"));
    await waitFor(() => expect(root.textContent).toContain(warning));
    press(root, t("staff.delete_confirm"));
    await waitFor(() => expect(bodiesOf(served, "DELETE ")).toHaveLength(1));
  });
});

describe("the delete of a wargame", () => {
  it("cannot be confirmed while its problems could not be read, and says so", async () => {
    const { root, served } = await opened({ "GET /api/staff/problems/": () => refusal(503, "unavailable") });
    press(root, t("staff.delete"));
    await waitFor(() => expect(root.querySelector(".editor-strip-danger")?.textContent).toContain(t("error.unavailable")));
    expect(button(root, t("staff.delete_confirm")).disabled).toBe(true);
    served.answers["GET /api/staff/problems/"] = () => json([]);
    press(root.querySelector(".editor-strip-danger")!, t("common.reload"));
    await waitFor(() => expect(button(root, t("staff.delete_confirm")).disabled).toBe(false));
  });
});

describe("a save of a wargame", () => {
  it("sends every tab as it stands with the revision that was read, and the next save with the revision that one made", async () => {
    const { root, name, save } = await opened();
    expect(button(root, t("staff.save")).disabled).toBe(true);
    expect(field(root, t("staff.wargame.image")).value).toBe("img-1");
    type(name, "New name");
    type(field(root, t("staff.wargame.tech")), "New lead");
    type(field(root, t("staff.wargame.about")), "New about");
    choose(field(root, t("staff.wargame.image")), "img-2");
    choose(field(root, t("staff.wargame.port")), "8080");
    type(field(root, t("staff.wargame.ids_rules")), "# none\n");
    type(field(root, t("staff.round.mission_name")), "Open the site");
    expect(await save()).toEqual({
      base_revision: 4, wargame: { name: "New name", lead: "New lead", about: "New about" },
      document: { ...DOCUMENT, image: "img-2", port: 8080, ids_rules: "# none\n", missions: [{ key: "step-1", name: "Open the site", check: "request /" }] },
    });
    type(name, "Newer name");
    expect((await save()).base_revision).toBe(5);
  });

  it("sends a new objective under a key of its own with the judge file it needs, and no request aims at a removed one", async () => {
    const { root, save } = await opened();
    const objectives = panel(root, "objectives");
    press(objectives, t("staff.remove"));
    press(objectives, t("staff.wargame.objective_add"));
    const added = objectives.querySelectorAll(".line-grid")[1]!;
    type(field(added, t("staff.wargame.objective_name")), "Shell");
    choose(field(added, t("staff.wargame.judge")), "check");
    type(field(added, t("staff.wargame.check_name")), "shell-opened");
    const { document } = await save();
    expect(document.objectives).toEqual([DOCUMENT.objectives[1], { key: "objective-2", name: "Shell", judge: "check", check: "shell-opened" }]);
    expect(document.judge_files).toEqual(["reset", "check"]);
    expect(document.attack_requests.map((entry) => entry.objectives)).toEqual([[], ["all"]]);
  });

  it("sends 57.5% typed key by key as an objective's share of 0.575, and a change of the judge starts the new one at its least and changes nothing else", async () => {
    const { root, save } = await opened();
    const line = panel(root, "objectives").querySelectorAll(".line-grid")[1]!;
    const share = field(line, t("staff.wargame.coverage"));
    expect(share.value).toBe("100");
    for (const text of ["", "5", "57.", "57.5"]) {
      type(share, text);
      expect(share.value).toBe(text);
    }
    expect((await save()).document.objectives[1]).toEqual({ ...DOCUMENT.objectives[1], coverage: 0.575 });
    type(share, "x");
    choose(field(line, t("staff.wargame.judge")), "values_any");
    expect(field(line, t("staff.wargame.min_matched")).value).toBe("1");
    expect(field(line, t("staff.wargame.objective_name")).value).toBe(DOCUMENT.objectives[1]!.name);
  });

  it("sends a new customer request with what is read first and what its answer must hold", async () => {
    const { root, rows, save } = await opened();
    press(panel(root, "requests").querySelectorAll(".editor-group.span-2")[0]!, t("staff.wargame.request_add"));
    const row = rows()[1]!;
    expect(row.querySelector("summary")!.textContent).toBe("GET /");
    type(field(row, t("staff.wargame.request_title")), "Sign in");
    type(field(row, t("staff.wargame.prefetch_from")), "/login/");
    type(field(row, t("staff.wargame.prefetch_pattern")), "token=(?P<token>.+)");
    type(field(row, t("staff.wargame.request")), "POST /login/\n\nuser=a&token={token}");
    type(field(row, t("staff.wargame.expected_status")), "302");
    type(field(row, t("staff.wargame.expected_text")), "Welcome");
    expect((await save()).document.benign_requests).toEqual([DOCUMENT.benign_requests[0], {
      name: "benign-4", title: "Sign in", expected_status: 302, expected_text: "Welcome",
      request: { method: "POST", path: "/login/", data: { user: "a", token: "{token}" }, prefetch: { from: "/login/", pattern: "token=(?P<token>.+)" } },
    }]);
  });

  it("sends an attack only as what it was switched to, a tool or a request, with the objectives ticked for it", async () => {
    const { rows, save } = await opened();
    const [, search, dump] = rows() as [Element, Element, Element];
    press(search, t("staff.wargame.sends.tool"));
    type(field(search, t("staff.wargame.command")), `sqlmap -u "{target}/a b" --dump`);
    fireEvent.click([...search.querySelectorAll("label.check")].find((one) => one.textContent === "All accounts")!.querySelector("input")!);
    press(dump, t("staff.wargame.sends.request"));
    type(field(dump, t("staff.wargame.expect")), "");
    expect((await save()).document.attack_requests).toEqual([
      { name: "attack-1", title: "Search", expect: "SQL", tool: "sqlmap", args: ["-u", "{target}/a b", "--dump"], objectives: ["some", "all"] },
      { name: "attack-2", title: "Dump", request: { method: "GET", path: "/" }, objectives: ["some", "all"] },
    ]);
  });

  it("that is refused names each field in Korean, leads to the tab that holds it, which counts them and says why there, but not of the judge files no tab shows", async () => {
    const nth = (label: string, n: number) => t("staff.field.nth", { field: label, n });
    const refused: Array<[string, string, string]> = [
      ["wargame.name", t("staff.wargame.name"), "site"], ["wargame.lead", t("staff.wargame.tech"), "site"], ["wargame.about", t("staff.wargame.about"), "site"],
      ["document.image", t("staff.wargame.image"), "site"], ["document.port", t("staff.wargame.port"), "site"],
      ["document.objectives[1].name", nth(t("staff.wargame.objectives"), 2), "objectives"],
      ["document.benign_requests[0].expected_status", nth(t("staff.wargame.benign"), 1), "requests"], ["document.attack_requests[1].expect", nth(t("staff.wargame.attack"), 2), "requests"],
      ["document.ids_rules", t("staff.wargame.ids_rules"), "ids"], ["document.missions[0].name", nth(t("staff.wargame.missions"), 1), "missions"],
    ];
    const { root, name, save } = await opened({
      "PUT ": () => json({ errors: [...refused.map(([path]) => ({ path, code: "required", params: {} })), { path: "document.judge_files", code: "required", params: { choices: ["reset", "check"] } }] }, 400),
    });
    type(name, "New name");
    await save();
    expect([...root.querySelectorAll(".error-list li")].map((line) => [line.querySelector(".error-path")!.textContent, line.querySelector("a")!.getAttribute("href")]))
      .toEqual(refused.map(([, label, tab]) => [label, `/staff/wargames/w1${tab === "site" ? "" : `?tab=${tab}`}`]));
    for (const tab of ["site", "objectives", "requests", "ids", "missions", "check"]) {
      const count = refused.filter(([, , holds]) => holds === tab).length;
      const [shown, above] = [panel(root, tab), tab === "site" ? 2 : 0];
      expect([tab, above + new Set([...shown.querySelectorAll(".field-error")].map((note) => note.closest("label, details, .stack-sm"))).size]).toEqual([tab, count]);
      expect([...root.querySelectorAll(".tab")].map((one) => one.textContent)).toContain(tFor("staff.wargame.tab", tab) + (count > above ? t("staff.wargame.tab_errors", { count: count - above }) : ""));
    }
    expect([...root.querySelectorAll(".editor-card > .fields > .editor-section .field-error")]).toHaveLength(2);
    expect(fold(root).open).toBe(true);
    expect(name.value).toBe("New name");
  });

  it("over a newer revision keeps the edit until a reload brings that revision", async () => {
    const { root, world, served, name } = await opened({ "PUT ": () => refusal(409, "stale_revision", "", { current_revision: 5 }) });
    vi.stubGlobal("confirm", () => true);
    type(name, "Edited");
    press(root, t("staff.save"));
    await waitFor(() => expect(root.textContent).toContain(t("staff.wargame.stale")));
    const read = served.answers["GET "]!;
    served.answers["GET "] = () => refusal(503, "unavailable");
    press(root, t("common.reload"));
    await waitFor(() => expect(root.textContent).not.toContain(t("staff.wargame.stale")));
    await waitFor(() => expect(buttons(root, t("common.reload"))).toHaveLength(1));
    served.answers["GET "] = read;
    press(root, t("common.reload"));
    await waitFor(() => expect(buttons(root, t("common.reload"))).toHaveLength(0));
    await settled();
    expect(name.value).toBe("Edited");
    press(root, t("staff.save"));
    await waitFor(() => expect(buttons(root, t("common.reload"))).toHaveLength(1));
    world.stored = { ...STORED, name: "Someone else's", revision: 5 };
    press(root, t("common.reload"));
    await waitFor(() => expect(name.value).toBe("Someone else's"));
  });

  it("reads the range and the check again, which are now of an earlier version", async () => {
    const { root, world, name, save } = await opened({}, { range: READY });
    await waitFor(() => expect(root.textContent).toContain(t("staff.wargame.version", { number: 1 })));
    await waitFor(() => expect(root.textContent).toContain(t("staff.wargame.range.ready")));
    expect(root.textContent).not.toContain(t("staff.wargame.range.outdated"));
    type(name, "New name");
    Object.assign(world, { range: { ...READY, outdated: true }, check: { ...CHECK, version: 2, state: null, check_state: "unchecked" } });
    await save();
    await waitFor(() => expect(root.textContent).toContain(t("staff.wargame.range.outdated")));
    await waitFor(() => expect(root.textContent).toContain(t("staff.wargame.version", { number: 2 })));
    expect(root.textContent).not.toContain(t("staff.wargame.check_state.failed"));
  });
});

describe("테스트", () => {
  const RANGE_STREAM = allocationStream(READY.allocation);
  const BUILDING_WORDS = t("staff.wargame.range.building", { elapsed: "" }).trim();
  const rangeCalls = (served: { calls: Array<{ call: string }> }) => served.calls.map(({ call }) => call).filter((call) => call.includes("range/") && !call.startsWith("GET"));
  const live = () => waitFor(() => expect(FakeEventSource.liveAt(RANGE_STREAM)).toBeDefined());

  it("opens a range, says at once that it is being built, and sends the row once its stream says it is ready", async () => {
    let made = () => undefined as void;
    const { root, rows, world, served } = await opened({
      "POST range/": () => new Promise<Response>((done) => {
        made = () => {
          world.range = BUILDING;
          done(json(BUILDING, 201));
        };
      }),
    });
    const range = [...root.querySelectorAll(".editor-group")].find((one) => one.querySelector(".label")?.textContent === t("staff.wargame.try"))!;
    press(rows()[2]!, t("staff.wargame.try"));
    await waitFor(() => expect(range.textContent).toContain(BUILDING_WORDS));
    expect(button(range, t("staff.wargame.range_open")).disabled).toBe(true);
    await waitFor(() => expect(rangeCalls(served)).toEqual(["POST range/"]));
    made();
    await live();
    const reads = bodiesOf(served, "GET range/").length;
    sayOn(RANGE_STREAM, MOVED);
    await waitFor(() => expect(bodiesOf(served, "GET range/")).toHaveLength(reads + 1));
    expect(rangeCalls(served)).toEqual(["POST range/"]);
    world.range = READY;
    sayOn(RANGE_STREAM, { ...MOVED, ready: true });
    await waitFor(() => expect(bodiesOf(served, TRY)).toEqual([{ kind: "attack", entry: { title: "Dump", expect: "SQL", tool: "sqlmap", args: ["-u", "{target}/"] } }]));
    await waitFor(() => expect(rows()[2]!.querySelector(".try-answer")).not.toBeNull());
  });

  it.each([
    ["an attack", 1, { kind: "attack", status: null, answered: null, body: "| admin | x |", lost: [{ key: "all", name: "All accounts" }] },
      [[t("staff.wargame.try.lost"), "All accounts"], [t("staff.wargame.try.alerts"), t("staff.wargame.try.count", { count: 3 })]], 2],
    ["a customer request", 0, { answered: false },
      [[t("staff.wargame.try.status"), "200"], [t("staff.wargame.try.answered"), t("mark.no")], [t("staff.wargame.try.alerts"), t("staff.wargame.try.count", { count: 3 })]], 0],
  ])("shows what %s did, its alerts, and how long the range is now kept", async (_what, index, answer, facts, picks) => {
    const { root, rows, world } = await opened({
      [TRY]: () => {
        world.range = { ...READY, expires_at: new Date(Date.now() + 29.5 * 60_000).toISOString() };
        return json({ ...ANSWER, ...answer });
      },
    }, { range: READY });
    const row = rows()[index]!;
    press(row, t("staff.wargame.try"));
    await waitFor(() => expect(row.querySelector(".try-answer")).not.toBeNull());
    expect([...row.querySelectorAll(".facts-inline > div")].map((fact) => [...fact.children].map((one) => one.textContent))).toEqual(facts);
    expect([...row.querySelectorAll("tbody tr")].map((line) => line.querySelectorAll("td")[1]!.textContent)).toEqual(["942100", "949110"]);
    expect(buttons(row, t("staff.wargame.pick"))).toHaveLength(picks);
    await waitFor(() => expect(root.textContent).toContain(t("staff.wargame.range.expires", { minutes: 30 })));
    if (!picks) return;
    press(row, t("staff.wargame.pick"));
    expect(field(row, t("staff.wargame.expect")).value).toBe(LIBINJECTION.signature);
  });

  it.each([
    ["of an earlier version", { ...READY, outdated: true }, { ...READY, outdated: true }, ["DELETE range/", "POST range/", TRY]],
    ["that another tab returned", READY, CLOSED, ["POST range/", TRY]],
  ])("sends into a new range instead of one %s", async (_what, shown, found, calls) => {
    const { root, rows, world, served } = await opened({
      "POST range/": () => {
        world.range = { ...READY, version: 2 };
        return json(world.range, 201);
      },
    }, { range: shown });
    await waitFor(() => expect(root.textContent).toContain(t("staff.wargame.range.ready")));
    expect(buttons(panel(root, "requests"), t("staff.wargame.range_reopen"))).toHaveLength(shown.outdated ? 1 : 0);
    world.range = found;
    press(rows()[0]!, t("staff.wargame.try"));
    await waitFor(() => expect(rangeCalls(served)).toEqual(calls));
    await waitFor(() => expect(rows()[0]!.querySelector(".try-answer")).not.toBeNull());
    expect(root.textContent).not.toContain(t("staff.wargame.range.outdated"));
  });

  it("waits 19 minutes for a tool, and says so when none comes back in 21", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"], shouldAdvanceTime: true });
    const { rows, served } = await opened({ [TRY]: () => new Promise(() => undefined) }, { range: READY });
    const row = rows()[2]!;
    press(row, t("staff.wargame.try"));
    await waitFor(() => expect(bodiesOf(served, TRY)).toHaveLength(1));
    await vi.advanceTimersByTimeAsync(19 * 60_000);
    expect(row.querySelector(".field-error")).toBeNull();
    await vi.advanceTimersByTimeAsync(2 * 60_000);
    await waitFor(() => expect(row.querySelector(".field-error")?.textContent).toBe(t("error.timeout")));
  });

  it("says a range that failed to build was not built, not that it was returned", async () => {
    const { root, rows, world } = await opened({
      "POST range/": () => {
        world.range = BUILDING;
        return json(BUILDING, 201);
      },
    }, { range: CLOSED });
    await waitFor(() => expect(root.textContent).toContain(t("staff.wargame.range.closed")));
    press(rows()[0]!, t("staff.wargame.try"));
    await live();
    world.range = { ...CLOSED, closed_reason: "range_build_failed" };
    sayOn(RANGE_STREAM, { ...MOVED, closed: true });
    await waitFor(() => expect(rows()[0]!.textContent).toContain(t("error.range_build_failed")));
    expect(root.textContent).toContain(t("staff.wargame.range.build_failed"));
    expect(root.textContent).not.toContain(t("staff.wargame.range.closed"));
  });

  it("sends nothing once the editor is left while the range builds", async () => {
    const { rows, world, served, unmount } = await opened({
      "POST range/": () => {
        world.range = BUILDING;
        return json(BUILDING, 201);
      },
    });
    press(rows()[0]!, t("staff.wargame.try"));
    await live();
    const waiting = FakeEventSource.liveAt(RANGE_STREAM)!;
    unmount();
    expect(waiting.closed).toBe(true);
    world.range = READY;
    waiting.said({ ...MOVED, ready: true });
    await new Promise((done) => setTimeout(done, 50));
    expect(rangeCalls(served)).toEqual(["POST range/"]);
  });

  it("has buttons that take the range another tab opened meanwhile and return it", async () => {
    const { root, world, served } = await opened({
      "POST range/": () => {
        world.range = READY;
        return refusal(409, "range_open");
      },
    });
    press(panel(root, "requests"), t("staff.wargame.range_open"));
    await waitFor(() => expect(root.textContent).toContain(t("staff.wargame.range.ready")));
    expect(root.querySelector(".field-error")).toBeNull();
    press(panel(root, "requests"), t("staff.wargame.range_close"));
    await waitFor(() => expect(root.textContent).toContain(t("staff.wargame.range.closed")));
    expect(rangeCalls(served)).toEqual(["POST range/", "DELETE range/"]);
    await waitFor(() => expect(button(panel(root, "requests"), t("staff.wargame.range_open")).disabled).toBe(false));
  });
});

describe("the check of a wargame", () => {
  const CHECK_STREAM = allocationStream(CHECK.allocation);

  it("starts only on what is saved, follows its range through a lost read, and tells the list once when it ends", async () => {
    const { root, name, world, served, onChanged } = await opened({
      "POST check/": () => {
        world.check = RUNNING;
        return json({}, 202);
      },
    }, { check: null });
    const start = button(panel(root, "check"), t("staff.wargame.check"));
    type(name, "Edited");
    expect(start.disabled).toBe(true);
    type(name, STORED.name);
    fireEvent.click(start);
    await waitFor(() => expect(FakeEventSource.liveAt(CHECK_STREAM)).toBeDefined());
    expect(bodiesOf(served, "POST check/")).toHaveLength(1);
    expect(start.disabled).toBe(true);
    const read = served.answers["GET check/"]!;
    served.answers["GET check/"] = () => Promise.reject(new TypeError("network down"));
    sayOn(CHECK_STREAM, MOVED);
    await waitFor(() => expect(root.textContent).toContain(t("error.network")));
    served.answers["GET check/"] = read;
    world.check = { ...CHECK, state: "finished", check_state: "passed" };
    sayOn(CHECK_STREAM, MOVED);
    await waitFor(() => expect(root.textContent).toContain(`${t("staff.wargame.version", { number: 1 })}${t("staff.wargame.check_state.passed")}`));
    expect(root.textContent).not.toContain(t("error.network"));
    expect(onChanged).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(FakeEventSource.liveAt(CHECK_STREAM)).toBeUndefined());
  });

  it.each([
    [[], "range"],
    [["range_ready", "check_clean"], "requests"],
    [["range_ready", "benign_answered"], "results"],
  ] as const)("says beside the time what a running check does once %j are told", async (codes, stage) => {
    const lines = codes.map((code) => ({ code, subject: "", passed: true, detail: "", note: "", params: {} }));
    const { root } = await opened({}, { check: { ...CHECK, state: "running", check_state: "unchecked", lines } });
    const actions = button(panel(root, "check"), t("staff.wargame.check")).parentElement!;
    await waitFor(() => expect(actions.textContent).toContain(t(`staff.wargame.check_stage.${stage}`)));
  });

  it("counts from the press, in place of the last result, while the cloud is still asked for the range", async () => {
    let refuse = () => undefined as void;
    const { root } = await opened({ "POST check/": () => new Promise((resolve) => { refuse = () => resolve(refusal(503, "range_unavailable")); }) });
    const start = button(panel(root, "check"), t("staff.wargame.check"));
    const actions = start.parentElement!;
    const said = () => actions.querySelector(".badge")?.textContent;
    await waitFor(() => expect(actions.textContent).toContain(t("staff.wargame.check_state.failed")));
    fireEvent.click(start);
    await waitFor(() => expect(said()).toBe(t("staff.wargame.check_running", { elapsed: "00:00" })));
    expect(actions.textContent).not.toContain(t("staff.wargame.check_state.failed"));
    refuse();
    await waitFor(() => expect(root.textContent).toContain(t("error.range_unavailable")));
    expect(actions.textContent).toContain(t("staff.wargame.check_state.failed"));
    expect(said()).toBeUndefined();
  });

  it.each([
    ["before its first check", null, null, true],
    ["after a failed first check", null, CHECK, true],
    ["once its first check has passed", null, { ...CHECK, state: "finished", check_state: "passed" }, false],
    ["with an earlier version passed", 1, CHECK, false],
  ])("says %s whether passing will put the wargame on the learners' page", async (_when, passed_version, check, says) => {
    const { root } = await opened({}, { stored: { ...STORED, passed_version }, check });
    const actions = button(panel(root, "check"), t("staff.wargame.check")).parentElement!;
    await waitFor(() => expect(actions.textContent).toContain(check ? t("staff.wargame.version", { number: 1 }) : ""));
    expect(actions.textContent!.includes(t("staff.wargame.check_first"))).toBe(says);
  });

  it("that had ended shows its lines by group, opens the groups with a failure and says there what failed, and tells the list nothing", async () => {
    const line = (code: string, subject: string, passed: boolean, note: string, params: object) => ({ code, subject, passed, detail: "english words", note, params });
    const { root, onChanged } = await opened({}, {
      check: {
        ...CHECK, lines: [
          line("range_ready", "", true, "", {}),
          line("ids_rules", "", false, "at_line", { line: 9 }),
          line("benign_answered", "benign-1", true, "answered", { status: 200, alerts: [LIBINJECTION] }),
          line("benign_answered", "benign-1", false, "answered", { status: 403, alerts: [LIBINJECTION] }),
          line("attack_alerted", "attack-1", false, "alerted", { expect: "SQL", alerts: [] }),
          line("attack_alerted", "attack-2", true, "alerted", { expect: "SQL", alerts: [LIBINJECTION, ANOMALY] }),
          line("objective_lost", "all", true, "taken", { requests: ["attack-2"] }),
        ],
      },
    });
    await waitFor(() => expect(root.querySelectorAll(".check-group")).toHaveLength(4));
    const no = t("mark.no");
    expect([...root.querySelectorAll<HTMLDetailsElement>(".check-group")].map((group) => [
      group.querySelector("summary")!.textContent, group.open, [...group.querySelectorAll("tbody tr")].map((row) => [...row.querySelectorAll("td")].map((cell) => cell.textContent)),
    ])).toEqual([
      [`${t("staff.wargame.check_group.prepare")}${t("staff.wargame.check_count", { passed: 1, total: 2 })}`, true,
        [[t("staff.wargame.check_line.range_ready"), "", ""], [t("staff.wargame.check_line.ids_rules"), no, t("error.at_line", { line: 9, message: "english words" })]]],
      [`${t("staff.wargame.check_group.benign_answered")}${t("staff.wargame.check_count", { passed: 1, total: 2 })}`, true,
        [["Front page", "", "WAF 942100"], ["Front page", no, `${t("staff.wargame.check_note.status", { status: 403 })}WAF 942100${LIBINJECTION.signature}`]]],
      [`${t("staff.wargame.check_group.attack_alerted")}${t("staff.wargame.check_count", { passed: 1, total: 2 })}`, true, [["Search", no, t("staff.wargame.check_note.no_alert")], ["Dump", "", "WAF 942100"]]],
      [`${t("staff.wargame.check_group.objective_lost")}${t("staff.wargame.check_count", { passed: 1, total: 1 })}`, false, [["All accounts"]]],
    ]);
    expect(onChanged).not.toHaveBeenCalled();
  });

  it("with no attack request says beside 목표별 공격 성공 that it was not tried, in place of a count", async () => {
    const { root } = await opened({}, { check: { ...CHECK, lines: [{ code: "objective_lost", subject: "all", passed: true, detail: "", note: "not_tried", params: {} }] } });
    await waitFor(() => expect(root.querySelector(".check-group summary")?.textContent).toBe("목표별 공격 성공공격 요청이 없어 시도하지 않음"));
  });
});

describe("a wargame's page", () => {
  it("of a new one shows the site the first free number will answer on, sends nothing to a range before it is saved, and saves it on port 80 with nothing else filled in", async () => {
    const CREATE = "POST /api/staff/wargames/";
    const served = serve({
      "GET /api/staff/wargames/": () => json([STORED, { ...STORED, id: "w3", site: "w3.range.example.org" }]), "GET /api/staff/images/": () => json([]), [CREATE]: () => json({ ...STORED, id: "w2" }, 201),
    });
    const onSaved = vi.fn();
    const { container: root } = render(<WargameEditor wargameId={null} onSaved={onSaved} onChanged={() => undefined} onDeleted={() => undefined} />);
    await waitFor(() => expect(root.textContent).toContain("w2.range.example.org"));
    expect(button(panel(root, "check"), t("staff.wargame.check")).disabled).toBe(true);
    press(panel(root, "requests"), t("staff.wargame.request_add"));
    expect(button(panel(root, "requests"), t("staff.wargame.try")).disabled).toBe(true);
    press(root.querySelector(".entry-row")!, t("staff.remove"));
    type(field(root, t("staff.wargame.name")), "Shop");
    press(root, t("staff.save"));
    await waitFor(() => expect(onSaved).toHaveBeenCalledWith("w2"));
    expect(bodiesOf(served, CREATE)).toEqual([{
      wargame: { name: "Shop", lead: "", about: "" },
      document: { image: "", port: 80, judge_files: [], ids_rules: "", objectives: [], benign_requests: [], attack_requests: [], missions: [] },
    }]);
  });

  it("says why one in use cannot be deleted, and lets it be tried again", async () => {
    const { root } = await opened({ "DELETE ": () => refusal(409, "in_use") });
    press(root, t("staff.delete"));
    press(root, t("staff.delete_confirm"));
    await waitFor(() => expect(root.textContent).toContain(t("staff.wargame.in_use")));
    expect(button(root, t("staff.delete")).disabled).toBe(false);
  });

  it("says of a save and of a refused delete only the one that came last, whatever their order", async () => {
    const { root, served, name, save } = await opened({ "DELETE ": () => refusal(409, "in_use") });
    vi.stubGlobal("confirm", () => true);
    const said = () => [t("staff.saved"), t("staff.wargame.in_use")].filter((line) => root.textContent!.includes(line));
    const refusedDelete = async () => {
      press(root, t("staff.delete"));
      press(root, t("staff.delete_confirm"));
      await waitFor(() => expect(said()).toContain(t("staff.wargame.in_use")));
    };
    await refusedDelete();
    type(name, "New name");
    expect(said()).toEqual([t("staff.wargame.in_use")]);
    await save();
    expect(said()).toEqual([t("staff.saved")]);
    await refusedDelete();
    expect(said()).toEqual([t("staff.wargame.in_use")]);
    const stored = served.answers["PUT "]!;
    let answer = () => {};
    served.answers["PUT "] = async (...asked) => {
      await new Promise<void>((resolve) => (answer = resolve));
      return stored(...asked);
    };
    type(name, "Newer name");
    press(root, t("staff.save"));
    expect(said()).toEqual([]);
    await refusedDelete();
    answer();
    await waitFor(() => expect(said()).toEqual([t("staff.saved")]));
  });

  it("drops the refusal of a delete once another tab is opened", async () => {
    const { root } = await opened({ "DELETE ": () => refusal(409, "in_use") });
    press(root, t("staff.delete"));
    press(root, t("staff.delete_confirm"));
    await waitFor(() => expect(root.textContent).toContain(t("staff.wargame.in_use")));
    act(() => moveTo("/staff/wargames/w1?tab=check"));
    await waitFor(() => expect(root.textContent).not.toContain(t("staff.wargame.in_use")));
    act(() => moveTo("/staff/wargames/w1"));
  });

  it("says after a save which version learners open until the new one is checked", async () => {
    const { root, served, name, save } = await opened();
    const stored = served.answers["PUT "]!;
    const told = t("staff.wargame.learners_open", { number: 1 });
    expect(root.textContent).not.toContain(told);
    served.answers["PUT "] = async (...asked) => {
      const now = await (await stored(...asked)).json();
      return json({ ...now, passed_version: 1, version: { ...now.version, number: 2, check_state: "" } });
    };
    type(name, "New name");
    await save();
    expect(root.querySelector(".editor-strip-ok")!.textContent).toBe(t("staff.saved") + told);
  });

  it("drops the line of a failed export once a save is pressed", async () => {
    const { root, name, save } = await opened();
    await unfold(root);
    press(root, t("staff.export"));
    await waitFor(() => expect(root.querySelector(".editor-strip-danger")?.textContent).toBe(t("error.not_found")));
    type(name, "New name");
    await save();
    expect([...root.querySelectorAll(".editor-strip")].map((strip) => strip.textContent)).toEqual([t("staff.saved")]);
  });

  it("gives the wargame as a file named by its number", async () => {
    const { root } = await opened({ "GET export/": () => json({ document: DOCUMENT }) });
    const files = downloads();
    await unfold(root);
    press(root, t("staff.export"));
    await waitFor(() => expect(files.map((file) => file.name)).toEqual(["wargame-w1.json"]));
    expect(JSON.parse(await files[0]!.text)).toEqual({ document: DOCUMENT });
  });
});
