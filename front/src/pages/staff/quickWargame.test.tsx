import { act, fireEvent, render } from "@testing-library/preact";
import { describe, expect, it, vi } from "vitest";
import { BAKE_REREAD_MS } from "../../panes/staff/wargameRange";
import { matched, usePlace } from "../../router";
import { routes } from "../../routes";
import { t } from "../../strings";
import { allocationStream, FakeEventSource } from "../../testing/fakeEventSource";
import { button, buttons, field, press, settled, type } from "../../testing/page";
import { json, refusal, serve } from "../../testing/serve";
import { SignedIn } from "../../testing/signedIn";

const SAVED = "2026-12-24T00:00:00Z";
const QUICK = "/staff/wargames/quick";
const W3 = "/staff/wargames/w3";
const CREATE = "POST /api/staff/wargames/";
const READ = "GET /api/staff/wargames/w3/";
const SAVE = "PUT /api/staff/wargames/w3/";
const CHECK = "POST /api/staff/wargames/w3/check/";
const PROGRESS = "GET /api/staff/wargames/w3/check/";
const DOCUMENT = { docker: "dokuwiki/dokuwiki:stable", judge_files: ["reset"], objectives: [{ key: "flag", name: "/flag.txt 파일의 플래그", judge: "values_any", min_matched: 1 }] };
const TEXTS = { lead: "공격자가 사이트 서버의 플래그를 노립니다.", about: "사이트의 코드는 고칠 수 없습니다. 공격자가 서버의 /flag.txt 파일에 든 플래그를 노립니다. 정상 고객은 라운드 내내 사이트를 이용합니다." };
const PROBLEM = { id: 40, wargame: "w3", side: "defence", title: "Wiki", summary: "", body: "", published: true, revision: 1, updated: SAVED };

type Run = { state: string; allocation: number | null; started: string; finished: string | null; lines: object[] };

const bakeLine = (step: string) => ({ code: "site_baked", subject: "", passed: false, detail: "", note: "bake_step", params: { step } });
const secondsAgo = (seconds: number) => new Date(Date.now() - seconds * 1000).toISOString();
const running = (more: Partial<Run> = {}): Run => ({ state: "running", allocation: null, started: secondsAgo(83), finished: null, lines: [], ...more });
const failed = (...lines: object[]): Run => ({ ...running(), state: "failed", finished: SAVED, lines });

function world(given: { run?: Run | null; checkState?: string; passed?: number | null; problems?: object[]; document?: object } = {}) {
  const held = { made: given.run !== undefined, name: "Wiki", revision: 4, document: DOCUMENT as object, run: null as Run | null, checkState: "unchecked", passed: null as number | null, problems: [] as object[], ...given };
  const stored = () => ({
    id: "w3", name: held.name, ...TEXTS, site: "w3.range.example.org", revision: held.revision, passed_version: held.passed, ready_ranges: 0, document: held.document, deleted: null, waf_files: [],
    version: { number: 1, saved: SAVED, author: "admin", check_state: held.checkState, check_result: held.run },
  });
  const taken = (body: any) => {
    Object.assign(held, { made: true, name: body.wargame.name, document: body.document, revision: held.revision + 1 });
    return json(stored());
  };
  const sent = serve({
    "GET /api/staff/wargames/": () => json(held.made ? [stored()] : []),
    [CREATE]: (body) => (taken(body), json(stored(), 201)),
    [READ]: () => json(stored()),
    [SAVE]: taken,
    "DELETE /api/staff/wargames/w3/": () => json(undefined, 204),
    [CHECK]: () => {
      held.run = running({ started: secondsAgo(0) });
      return json({ wargame: "w3", version: 1, allocation: null }, 202);
    },
    [PROGRESS]: () => json({ wargame: "w3", version: 1, check_state: held.checkState, ...(held.run ?? { state: null, allocation: null, started: null, finished: null, lines: [] }) }),
    "GET /api/staff/wargames/w3/range/": () => refusal(404, "not_found"),
    "GET /api/staff/problems/": () => json(held.problems),
    "GET /api/staff/problems/40/": () => json({ problem: PROBLEM, round: { time_limit_s: 1800, bot_steps: ["1"], missions: null }, start_posture: null }),
  }, "", () => json([]));
  const written = () => sent.calls.filter(({ call }) => !call.startsWith("GET ")).map(({ call, body }) => (body ? [call, body] : [call]));
  return { held, sent, written, reads: () => sent.called.filter((call) => call === PROGRESS).length };
}

function Routed() {
  const place = usePlace();
  for (const route of routes) {
    const params = matched(route.path, place.path);
    if (params) return <route.page params={params} />;
  }
  return null;
}

function open(address: string): Element {
  history.replaceState(null, "", address);
  window.dispatchEvent(new PopStateEvent("popstate"));
  return render(<SignedIn user="operator" staff><Routed /></SignedIn>).container;
}

function answering(): ReturnType<typeof vi.fn> {
  const asked = vi.fn(() => false);
  vi.stubGlobal("confirm", asked);
  return asked;
}

const at = () => location.pathname + location.search;
const main = (root: Element) => root.querySelector(".split-main")!;
const name = (root: Element) => field(main(root), t("staff.wargame.name"));
const docker = (root: Element) => field(main(root), t("staff.quick.docker"));
const make = (root: Element) => button(main(root), t("staff.quick.make"));
const shown = (root: Element) => [...main(root).querySelectorAll("button, a, .badge, .field-error")].map((one) => one.textContent);
const locked = (root: Element) => [name(root).closest("fieldset")!.disabled, make(root).disabled];
const MAKING = /^만드는 중 \d\d:\d\d$/;

async function filled(root: Element, image: string): Promise<void> {
  await vi.waitFor(() => expect(docker(root).value).toBe(image));
}

describe("a new wargame", () => {
  it("asks for a name and a Docker image and nothing else, and leads by hand to the whole editor", async () => {
    world();
    const root = open("/staff/wargames");
    await vi.waitFor(() => expect(root.querySelector(".pick-actions .btn-primary") !== null).toBe(true));
    fireEvent.click(root.querySelector(".pick-actions .btn-primary")!);
    expect(at()).toBe(QUICK);
    expect(main(root).textContent).toBe(["이름", "Docker 이미지", "만들기", "직접 설정"].join(""));
    expect(main(root).querySelectorAll("input")).toHaveLength(2);
    fireEvent.click(main(root).querySelector("a")!);
    expect(at()).toBe("/staff/wargames/new");
    await vi.waitFor(() => expect(root.querySelectorAll(".tab")).toHaveLength(6));
  });

  it("is created and checked by one press, and its own address shows the same fields locked with the time that has passed", async () => {
    const { written } = world();
    const root = open(QUICK);
    type(name(root), " Wiki ");
    type(docker(root), "docker pull dokuwiki/dokuwiki:stable");
    press(root, t("staff.quick.make"));
    await vi.waitFor(() => expect(at()).toBe(W3));
    expect(written()).toEqual([[CREATE, { wargame: { name: "Wiki", ...TEXTS }, document: DOCUMENT }], [CHECK]]);
    await filled(root, "dokuwiki/dokuwiki:stable");
    expect([name(root).value, ...locked(root)]).toEqual(["Wiki", true, true]);
    expect(shown(root)).toEqual(["만들기", expect.stringMatching(MAKING), "직접 설정"]);
    await vi.waitFor(() => expect(root.querySelector(".pick-row[aria-current] .pick-sub")?.textContent).toBe("버전 1 만드는 중"));
  });

  it("is asked about before its typed fields are left, and 직접 설정 takes them along with no question", async () => {
    world({ run: null, problems: [PROBLEM] });
    const asked = answering();
    const root = open(QUICK);
    type(name(root), "Shop");
    type(docker(root), "docker pull example/shop");
    await vi.waitFor(() => expect(root.querySelector(".is-beside .pick-row") !== null).toBe(true));
    fireEvent.click(root.querySelector(".is-beside .pick-row")!);
    expect([at(), asked.mock.calls]).toEqual([QUICK, [[t("staff.unsaved")]]]);
    fireEvent.click(main(root).querySelector("a")!);
    await filled(root, "example/shop");
    expect([at(), name(root).value, asked.mock.calls.length]).toEqual(["/staff/wargames/new", "Shop", 1]);
    fireEvent.click(root.querySelector(".is-beside .pick-row")!);
    expect([at(), asked.mock.calls.length]).toEqual(["/staff/wargames/new", 2]);
  });

  it("refused by the server says so under its field, stays filled in and makes nothing", async () => {
    const { sent, written } = world();
    sent.answers[CREATE] = () => refusal(400, "not_a_docker_image", "document.docker");
    const root = open(QUICK);
    type(docker(root), "Wiki Site");
    press(root, t("staff.quick.make"));
    await vi.waitFor(() => expect(docker(root).closest(".field")!.querySelector(".field-error")?.textContent).toBe(t("error.not_a_docker_image")));
    expect([at(), written().length, locked(root)]).toEqual([QUICK, 1, [false, false]]);
  });

  it("whose check did not start stays on the form, and the next press checks the one that was made", async () => {
    const { sent, written } = world();
    const starts = sent.answers[CHECK]!;
    sent.answers[CHECK] = () => refusal(503, "range_unavailable");
    const root = open(QUICK);
    type(name(root), "Wiki");
    type(docker(root), "dokuwiki/dokuwiki:stable");
    press(root, t("staff.quick.make"));
    await vi.waitFor(() => expect(shown(root)).toContain(t("error.range_unavailable")));
    expect(at()).toBe(QUICK);
    sent.answers[CHECK] = starts;
    press(root, t("staff.quick.make"));
    await vi.waitFor(() => expect(at()).toBe(W3));
    expect(written().map(([call]) => call)).toEqual([CREATE, CHECK, CHECK]);
  });
});

describe("a wargame that is being made", () => {
  it("shows its fields and the time again after a reload, and is read every 5 s until its range has a number", async () => {
    vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"] });
    const { held, reads } = world({ run: running() });
    const root = open(W3);
    await filled(root, "dokuwiki/dokuwiki:stable");
    await vi.waitFor(() => expect(shown(root)).toEqual(["만들기", "만드는 중 01:23", "직접 설정"]));
    expect(locked(root)).toEqual([true, true]);
    await settled();
    const before = reads();
    await act(async () => { await vi.advanceTimersByTimeAsync(BAKE_REREAD_MS); });
    expect(reads()).toBe(before + 1);
    held.run = { ...held.run!, allocation: 9 };
    await act(async () => { await vi.advanceTimersByTimeAsync(BAKE_REREAD_MS); });
    await vi.waitFor(() => expect(FakeEventSource.liveAt(allocationStream(9))).toBeDefined());
    await act(async () => { await vi.advanceTimersByTimeAsync(BAKE_REREAD_MS * 3); });
    expect(reads()).toBe(before + 2);
    expect(shown(root)[1]).toMatch(MAKING);
  });

  it("opens its published problem in the whole editor when it passes for the first time", async () => {
    vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"] });
    const { held } = world({ run: running() });
    const root = open(W3);
    await vi.waitFor(() => expect(shown(root)[1]).toMatch(MAKING));
    await settled();
    Object.assign(held, { run: { ...held.run!, state: "passed", finished: SAVED }, checkState: "passed", passed: 1, revision: 6, problems: [PROBLEM], document: { ...DOCUMENT, image: "img-1" } });
    await act(async () => { await vi.advanceTimersByTimeAsync(BAKE_REREAD_MS); });
    await vi.waitFor(() => expect(at()).toBe(`${W3}?tab=problems&problem=40`));
    await vi.waitFor(() => expect(field(root, t("staff.problem.title")).value).toBe("Wiki"));
    expect(root.querySelector(".tab[aria-current]")?.textContent).toBe("문제");
  });

  it("opens a problem of its own in the whole editor from its row in the list, and the form again on the way back", async () => {
    world({ run: running() });
    const root = open(W3);
    await vi.waitFor(() => expect(shown(root)[1]).toMatch(MAKING));
    await vi.waitFor(() => expect(root.querySelector(".is-beside .list-group a") !== null).toBe(true));
    fireEvent.click(root.querySelector(".is-beside .list-group a")!);
    await vi.waitFor(() => expect(field(root, t("staff.problem.title")).value).toBe(""));
    expect(at()).toBe(`${W3}?tab=problems&problem=new`);
    fireEvent.click(root.querySelector(".is-beside .pick-row")!);
    await vi.waitFor(() => expect(shown(root)[1]).toMatch(MAKING));
  });
});

describe("a wargame that could not be made", () => {
  it("says why in one line, and the next press saves only what changed, over what is stored, before it checks again", async () => {
    const attack_requests = [{ name: "attack-1", request: { path: "/" }, objectives: [] }];
    const { held, written } = world({ run: failed(bakeLine("pull")), checkState: "failed", document: { ...DOCUMENT, docker: "dokuwiki/dokuwikii", attack_requests } });
    const root = open(W3);
    await filled(root, "dokuwiki/dokuwikii");
    expect(shown(root)).toEqual(["만들기", "직접 설정", "삭제", t("staff.quick.failed.pull")]);
    held.revision = 7;
    type(docker(root), "https://hub.docker.com/r/dokuwiki/dokuwiki/tags");
    press(root, t("staff.quick.make"));
    await vi.waitFor(() => expect(shown(root)).toEqual(["만들기", expect.stringMatching(MAKING), "직접 설정"]));
    expect(written()).toEqual([[SAVE, { wargame: { name: "Wiki", ...TEXTS }, document: { ...DOCUMENT, docker: "dokuwiki/dokuwiki", attack_requests }, base_revision: 7 }], [CHECK]]);
    expect(at()).toBe(W3);
  });

  it("and has not changed is only checked again", async () => {
    const { written } = world({ run: failed({ ...bakeLine(""), code: "range_ready", note: "no_range", params: {} }), checkState: "failed" });
    const root = open(W3);
    await vi.waitFor(() => expect(shown(root)).toContain(t("staff.quick.failed.no_range")));
    press(root, t("staff.quick.make"));
    await vi.waitFor(() => expect(shown(root)[1]).toMatch(MAKING));
    expect(written()).toEqual([[CHECK]]);
  });

  it("is asked about before a changed field is left, and 직접 설정 opens the tabs with what was typed", async () => {
    const { written } = world({ run: failed(bakeLine("pull")), checkState: "failed" });
    const asked = answering();
    const root = open(W3);
    await filled(root, DOCUMENT.docker);
    type(docker(root), "example/shop");
    fireEvent.click(root.querySelector(".pick-actions .btn-primary")!);
    expect([at(), asked.mock.calls]).toEqual([W3, [[t("staff.unsaved")]]]);
    press(main(root), t("staff.quick.by_hand"));
    await vi.waitFor(() => expect(root.querySelectorAll(".tab")).toHaveLength(7));
    expect([docker(root).value, root.querySelector<HTMLDetailsElement>(".editor-fold")!.open, buttons(root, t("staff.export")).length]).toEqual(["example/shop", true, 1]);
    press(main(root), t("staff.save"));
    await vi.waitFor(() => expect(written()).toEqual([[SAVE, { wargame: { name: "Wiki", ...TEXTS }, document: { ...DOCUMENT, docker: "example/shop" }, base_revision: 4 }]]));
    expect(root.querySelectorAll(".tab")).toHaveLength(7);
  });

  it("names the line of the check that failed after the site was made, which leads to the 점검 tab", async () => {
    const passed = { ...bakeLine(""), passed: true, note: "", params: {} };
    const slow = { ...passed, code: "target_clock", passed: false, note: "seconds", params: { seconds: "+3.1" } };
    world({ run: failed(passed, slow), checkState: "failed" });
    const root = open(W3);
    await vi.waitFor(() => expect(shown(root)).toContain(t("staff.quick.failed.other")));
    const line = main(root).querySelector(".error-list li")!;
    expect(line.textContent).toBe(`${t("staff.wargame.check_line.target_clock")} ${t("staff.wargame.check_note.seconds", { seconds: "+3.1" })}`);
    fireEvent.click(line.querySelector("a")!);
    await vi.waitFor(() => expect(root.querySelector(".tab[aria-current]")?.textContent).toBe("점검"));
    expect([at(), main(root).querySelectorAll(".check-group").length]).toEqual([`${W3}?tab=check`, 2]);
  });

  it("can be deleted there", async () => {
    const { written } = world({ run: failed(bakeLine("answer")), checkState: "failed" });
    const root = open(W3);
    await vi.waitFor(() => expect(shown(root)).toContain(t("staff.quick.failed.answer")));
    press(main(root), t("staff.delete"));
    press(main(root), t("staff.delete_confirm"));
    await vi.waitFor(() => expect(at()).toBe("/staff/wargames"));
    expect(written()).toEqual([["DELETE /api/staff/wargames/w3/"]]);
  });

  it("but had passed before, so that it has a problem, keeps the whole editor", async () => {
    world({ run: failed(bakeLine("room")), checkState: "failed", problems: [PROBLEM] });
    const root = open(`${W3}?tab=problems&problem=40`);
    await vi.waitFor(() => expect(field(root, t("staff.problem.title")).value).toBe("Wiki"));
    expect([root.querySelectorAll(".tab").length, buttons(root, t("staff.quick.make")).length]).toEqual([7, 0]);
  });
});
