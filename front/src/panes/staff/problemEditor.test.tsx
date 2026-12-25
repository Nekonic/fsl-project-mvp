import { fireEvent, render, waitFor } from "@testing-library/preact";
import { describe, expect, it, vi } from "vitest";
import { errorLine, t, tFor } from "../../strings";
import { button, buttons, downloads, field, press, settled, type } from "../../testing/page";
import { bodiesOf, json, refusal, serve, type Answer } from "../../testing/serve";
import { SignedIn } from "../../testing/signedIn";
import type { DocumentBody, DraftPosture, SetupBody } from "./document";
import { ProblemEditor } from "./ProblemEditor";
import { useImports } from "./ProblemImport";

type Saved = DocumentBody & { base_revision?: number; round: SetupBody };

const OWN = 'alert http any any -> any any (msg:"own"; sid:9000001; rev:1;)\n';
const ADDED = `${OWN}alert http any any -> any any (msg:"added"; sid:9000002; rev:1;)\n`;
const SERVER = "/etc/nginx/defence/server.conf";
const HTTP = "/etc/nginx/defence/http.conf";
const STEPS = [{ key: "step-2", name: "Find the login", check: "request /login/" }];
const STORED = {
  problem: { id: 12, revision: 3, wargame: "w1", title: "First round", summary: "Old summary", body: "Old body", published: false },
  round: { time_limit_s: 900, bot_steps: ["1", "2"], missions: null as typeof STEPS | null },
  start_posture: null as DraftPosture | null,
};
const SAVE = "PUT /api/staff/problems/12/";
const RULES = t("pane.ids_rules");

async function opened(stored = STORED, answers: Record<string, Answer> = {}, { wargame = "w1", problem = 12 as number | null, onSaved = vi.fn() } = {}) {
  let held = stored;
  const served = serve({
    "GET /api/staff/problems/12/": () => json(held),
    [SAVE]: (body) => {
      const said = body as Saved;
      held = { ...held, ...said, problem: { ...held.problem, ...said.problem, revision: held.problem.revision + 1 } } as typeof STORED;
      return json(held);
    },
    "GET /api/staff/wargames/": () => json([
      { id: "w1", name: "First", passed_version: 1, waf_files: [SERVER, HTTP], ids_rules: OWN },
      { id: "w2", name: "Second", passed_version: null, waf_files: [SERVER, HTTP], ids_rules: OWN },
    ]),
    "GET /api/bot-steps/": () => json([{ id: "1" }, { id: "2" }, { id: "3" }]),
    ...answers,
  });
  const { container: root } = render(
    <SignedIn user="admin" staff>
      <ProblemEditor wargameId={wargame} problemId={problem} onSaved={onSaved} onDeleted={() => undefined} />
    </SignedIn>);
  await waitFor(() => expect(root.querySelector("fieldset")).not.toBeNull());
  await waitFor(() => expect(root.querySelector(".loading")).toBeNull());
  const saved = () => bodiesOf<Saved>(served, SAVE);
  return {
    root, served, saved, onSaved,
    title: field(root, t("staff.problem.title")),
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

function level(root: Element, step: string): HTMLInputElement {
  return [...root.querySelectorAll("label.check")].find((one) => one.textContent === tFor("bot_step", step))!.querySelector("input")!;
}

describe("a save of a problem", () => {
  it("sends every field as it stands with the revision that was read, and the next save with the revision that one made", async () => {
    const { root, title, save } = await opened();
    expect(button(root, t("staff.save")).disabled).toBe(true);
    type(title, "New title");
    type(field(root, t("staff.problem.summary")), "New summary");
    type(field(root, t("staff.problem.body")), "New body");
    type(field(root, t("staff.round.time_limit")), "20");
    for (const step of ["1", "3", "1"]) fireEvent.click(level(root, step));
    expect(await save()).toEqual({
      base_revision: 3, problem: { wargame: "w1", title: "New title", summary: "New summary", body: "New body", published: false },
      round: { time_limit_s: 1200, bot_steps: ["1", "2", "3"], missions: null }, start_posture: null,
    });
    expect(root.textContent).toContain(t("staff.saved"));
    type(title, "Newer title");
    expect(root.textContent).not.toContain(t("staff.saved"));
    expect((await save()).base_revision).toBe(4);
  });

  it.each([
    ["a stored 90 seconds as 1.5 minutes and sends them back untouched", 90, [], "1.5", 90],
    ["2.5 as it is typed and sends 150 seconds", 900, ["2", "2.", "2.5"], "2.5", 150],
  ])("shows %s", async (_what, stored, typed, shown, sent) => {
    const { root, title, save } = await opened({ ...STORED, round: { ...STORED.round, time_limit_s: stored } });
    const limit = field(root, t("staff.round.time_limit"));
    for (const text of typed) {
      type(limit, text);
      expect(limit.value).toBe(text);
    }
    type(title, "New title");
    expect((await save()).round.time_limit_s).toBe(sent);
    expect(limit.value).toBe(shown);
  });

  it("asks for no side, names one Agent level and sends the mission steps it holds", async () => {
    const { root, title, save } = await opened({ ...STORED, round: { ...STORED.round, missions: STEPS } });
    type(title, "New title");
    const labels = [...root.querySelectorAll(".label")].map((one) => one.textContent);
    expect(labels).toEqual(expect.arrayContaining([t("staff.round.bot_steps"), t("staff.round.missions")]));
    expect([...root.querySelectorAll("button")].filter((one) => one.textContent === tFor("side", "attack"))).toEqual([]);
    const sent = await save();
    expect([Object.keys(sent.problem).includes("side"), sent.round.missions]).toEqual([false, STEPS]);
  });

  it("sends the mission steps that were added, each under a key of its own", async () => {
    const { root, save } = await opened({ ...STORED, round: { ...STORED.round, missions: STEPS } });
    const rows = () => [...root.querySelectorAll(".line-grid")];
    press(root, t("staff.round.mission_add"));
    type(field(rows()[1]!, t("staff.round.mission_name")), "Scan");
    fireEvent.change(field(rows()[1]!, t("staff.round.mission_kind")), { target: { value: "command" } });
    type(field(rows()[1]!, t("staff.round.mission_value.command")), "nmap");
    press(root, t("staff.round.mission_add"));
    fireEvent.change(field(rows()[2]!, t("staff.round.mission_kind")), { target: { value: "loot" } });
    press(rows()[0]!, t("staff.remove"));
    expect((await save()).round.missions).toEqual([{ key: "step-3", name: "Scan", check: "command nmap" }, { key: "step-4", name: "", check: "loot" }]);
  });

  it("marks the field of a mission step that was refused, and no other", async () => {
    const { root, title, save } = await opened({ ...STORED, round: { ...STORED.round, missions: STEPS } },
      { [SAVE]: () => json({ errors: [{ path: "round.missions[0].check", code: "not_a_check", params: {} }] }, 400) });
    type(title, "New title");
    await save();
    await waitFor(() => expect([...root.querySelectorAll(".line-grid .is-bad")].map((one) => (one as HTMLInputElement).value)).toEqual([STEPS[0]!.check.split(" ").slice(1).join(" ")]));
  });

  it("that is refused names each field in Korean over the form, says why under the field and keeps what was typed", async () => {
    const refused: Array<[string, string]> = [
      ["problem.title", t("staff.problem.title")],
      ["problem.summary", t("staff.problem.summary")],
      ["round.time_limit_s", t("staff.round.time_limit")],
      ["round.bot_steps[0]", t("staff.field.nth", { field: t("staff.round.bot_steps"), n: 1 })],
      ["round.missions[0].name", t("staff.field.nth", { field: t("staff.round.missions"), n: 1 })],
      ["round", t("staff.round.title")],
      ["round.speed", `${t("staff.round.title")} / speed`],
      ["colour", `${t("staff.field.document")} / colour`],
      ["start_posture.suricata_rules", `${t("staff.problem.start_posture")} / ${RULES}`],
      [`start_posture.waf_files.${HTTP}`, `${t("staff.problem.start_posture")} / ${t("pane.waf")} / ${HTTP}`],
    ];
    const { root, title, save } = await opened(
      { ...STORED, round: { ...STORED.round, missions: STEPS }, start_posture: { suricata_rules: ADDED, waf_files: { [SERVER]: "y\n", [HTTP]: "x\n" } } },
      { [SAVE]: () => json({ errors: refused.map(([path], index) => ({ path, code: "invalid", line: index + 1, params: {} })) }, 400) });
    const at = (index: number) => errorLine({ path: "", code: "invalid", line: index + 1, params: {} });
    expect(root.querySelector(`[aria-label="${HTTP}"]`)).toBeNull();
    type(title, "New title");
    await save();
    expect(root.textContent).toContain(t("staff.save_errors_title"));
    expect([...root.querySelectorAll(".error-path")].map((one) => one.textContent)).toEqual(refused.map(([, name]) => name));
    expect([...root.querySelectorAll("fieldset .field-error")].map((one) => one.textContent)).toEqual([3, 2, 0, 1, 8, 9, 4].map(at));
    expect([...root.querySelectorAll(".editor.is-bad textarea")].map((one) => one.getAttribute("aria-label"))).toEqual([RULES, HTTP]);
    expect(title.value).toBe("New title");
  });
});

describe("the WAF and IDS settings a problem starts with", () => {
  const stores = (start_posture: DraftPosture | null) => ({ ...STORED, start_posture });
  const edit = (root: Element) => press(root, t("staff.problem.start_posture_edit"));
  const editors = (root: Element) => [...root.querySelectorAll<HTMLTextAreaElement>(".editor-text")].map((one) => [one.getAttribute("aria-label"), one.value]);

  it("are the wargame's own, shown read only, and count as unsaved only once something differs from them", async () => {
    const { root } = await opened();
    expect(root.querySelector("pre.code")?.textContent).toBe(OWN.trimEnd());
    expect(root.textContent).toContain(t("staff.problem.start_waf"));
    expect(editors(root)).toEqual([]);
    edit(root);
    expect(editors(root)).toEqual([[RULES, OWN], [SERVER, ""]]);
    expect(button(root, t("staff.save")).disabled).toBe(true);
    type(field(root, RULES), ADDED);
    expect(button(root, t("staff.save")).disabled).toBe(false);
    type(field(root, RULES), OWN);
    expect(button(root, t("staff.save")).disabled).toBe(true);
  });

  it.each<[string, DraftPosture | null, (root: Element) => void, DraftPosture | null]>([
    ["the changed rules and only the files with text", null, (root) => {
      edit(root);
      type(field(root, RULES), ADDED);
      press(root, "http.conf");
      type(field(root, HTTP), "limit_req_zone x;\n");
      press(root, "server.conf");
      type(field(root, SERVER), "  \n");
    }, { suricata_rules: ADDED, waf_files: { [HTTP]: "limit_req_zone x;\n" } }],
    ["no rules when only a file changed, so a later version of the wargame's reaches the problem", null, (root) => {
      edit(root);
      type(field(root, SERVER), "deny 192.0.2.1;\n");
    }, { suricata_rules: "", waf_files: { [SERVER]: "deny 192.0.2.1;\n" } }],
    ["nothing when the rules were cleared", { suricata_rules: ADDED, waf_files: {} }, (root) => type(field(root, RULES), ""), null],
    ["nothing when the wargame's own were put back", { suricata_rules: ADDED, waf_files: { [HTTP]: "x\n" } }, (root) => press(root, t("staff.problem.start_posture_own")), null],
    ["a stored file that was cleared and typed again as that file", { suricata_rules: "", waf_files: { [HTTP]: "x\n", "/etc/nginx/crs-setup.conf": "y\n" } }, (root) => {
      type(field(root, HTTP), "");
      type(field(root, HTTP), "deny 192.0.2.1;\n");
    }, { suricata_rules: "", waf_files: { [HTTP]: "deny 192.0.2.1;\n", "/etc/nginx/crs-setup.conf": "y\n" } }],
  ])("are saved as %s", async (_what, stored, change, sent) => {
    const { root, save } = await opened(stores(stored));
    change(root);
    expect((await save()).start_posture).toEqual(sent);
    expect(sent === null ? root.querySelector("pre.code")?.textContent : field(root, RULES).value).toBe(sent === null ? OWN.trimEnd() : sent.suricata_rules || OWN);
  });

  it("are asked about before the wargame's own replace what was typed", async () => {
    const { root } = await opened();
    const confirm = vi.fn().mockReturnValueOnce(false).mockReturnValue(true);
    vi.stubGlobal("confirm", confirm);
    edit(root);
    type(field(root, RULES), ADDED);
    press(root, t("staff.problem.start_posture_own"));
    expect(confirm).toHaveBeenCalledWith(t("staff.unsaved"));
    expect(field(root, RULES).value).toBe(ADDED);
    press(root, t("staff.problem.start_posture_own"));
    expect(editors(root)).toEqual([]);
  });
});

describe("publishing a problem", () => {
  it("sends the unsaved edits with it, and is taken back the same way", async () => {
    const { root, title, saved } = await opened();
    expect(root.textContent).toContain(t("staff.unpublished"));
    type(title, "New title");
    press(root, t("staff.publish"));
    await waitFor(() => expect(buttons(root, t("staff.unpublish"))).toHaveLength(1));
    expect(root.textContent).not.toContain(t("staff.unpublished"));
    press(root, t("staff.unpublish"));
    await waitFor(() => expect(buttons(root, t("staff.publish"))).toHaveLength(1));
    expect(saved().map(({ problem }) => [problem.title, problem.published])).toEqual([["New title", true], ["New title", false]]);
  });

  it("before a version of its wargame passed is refused with the way to the check, and the next save keeps a draft", async () => {
    const CREATE = "POST /api/staff/problems/";
    const { root, title, served, onSaved } = await opened(STORED, {
      [CREATE]: (body) => ((body as Saved).problem.published
        ? refusal(400, "wargame_not_checked", "problem.wargame", { choices: ["w1"] })
        : json({ ...(body as Saved), problem: { ...(body as Saved).problem, id: 40, revision: 1 } }, 201)),
    }, { wargame: "w2", problem: null });
    type(title, "New round");
    press(root, t("staff.publish"));
    await waitFor(() => expect(root.textContent).toContain(t("staff.problem.wargame_not_checked", { wargame: "w2 Second" })));
    await settled();
    expect([...root.querySelectorAll("a")].map((link) => [link.textContent, link.getAttribute("href")])).toEqual([[t("staff.problem.open_check"), "/staff/wargames/w2?tab=check&problem=new"]]);
    expect(root.textContent).not.toContain(t("staff.save_errors_title"));
    expect(onSaved).not.toHaveBeenCalled();
    press(root, t("staff.save"));
    await waitFor(() => expect(onSaved).toHaveBeenCalledWith(40));
    expect(bodiesOf<Saved>(served, CREATE).at(-1)).toEqual({
      problem: { wargame: "w2", title: "New round", summary: "", body: "", published: false },
      round: { time_limit_s: 1800, bot_steps: ["1", "2", "3"], missions: null }, start_posture: null,
    });
  });
});

describe("playing a problem from its editor", () => {
  const ranges = (...ids: Array<[number, string, string | null]>) => () => json(ids.map(([allocation, wargame, closed]) => ({ allocation, wargame, closed })));

  it.each([
    ["the range of its wargame that is open", ranges([65, "w2", null], [64, "w1", "2026-12-09T22:51:23Z"], [66, "w1", null]), "/allocations/66?problem=12&matchup=def_vs_bot&defence=admin", 0],
    ["a new range when none is open", ranges([64, "w1", "2026-12-09T22:51:23Z"]), "/allocations/77?problem=12&matchup=def_vs_bot&defence=admin", 1],
  ])("goes to %s", async (_what, listed, address, made) => {
    const OPEN = "POST /api/allocations/";
    const { root, served } = await opened(STORED, { "GET /api/allocations/": listed, [OPEN]: () => json({ allocation: 77 }, 201) });
    press(root, t("staff.problem.try_it"));
    await waitFor(() => expect(location.pathname + location.search).toBe(address));
    expect(bodiesOf(served, OPEN)).toHaveLength(made);
  });

  it("waits, and says so, while no range is free yet, and goes on by itself once one is", async () => {
    let tries = 0;
    const { root } = await opened(STORED, { "GET /api/allocations/": ranges(), "POST /api/allocations/": () => ((tries += 1) < 2 ? refusal(503, "range_not_free_yet", "", { retry_after: 0.05 }) : json({ allocation: 77 }, 201)) });
    press(root, t("staff.problem.try_it"));
    await waitFor(() => expect(root.textContent).toContain(t("home.range_wait", { seconds: 0 })));
    await waitFor(() => expect(location.pathname).toBe("/allocations/77"));
    expect(tries).toBe(2);
  });

  it.each([
    ["wargame_not_checked", t("staff.problem.wargame_not_checked", { wargame: "w2 Second" })], ["range_quota_full", t("error.range_quota_full")],
  ])("says why it cannot when the range is refused with %s", async (code, said) => {
    const { root } = await opened({ ...STORED, problem: { ...STORED.problem, wargame: "w2" } }, { "GET /api/allocations/": ranges(), "POST /api/allocations/": () => refusal(409, code) }, { wargame: "w2" });
    press(root, t("staff.problem.try_it"));
    await waitFor(() => expect(root.querySelector(".editor-strip-danger")?.textContent).toContain(said));
  });
});

describe("a problem's page", () => {
  it("holds the browser's tab open while an edit is unsaved", async () => {
    const { title, save } = await opened();
    const held = () => !window.dispatchEvent(new Event("beforeunload", { cancelable: true }));
    expect(held()).toBe(false);
    type(title, "New title");
    expect(held()).toBe(true);
    await save();
    expect(held()).toBe(false);
  });

  it("says of a save and of a refused delete only the one that came last, whatever their order", async () => {
    const { root, served, title, save } = await opened(STORED, { "DELETE /api/staff/problems/12/": () => refusal(409, "in_use") });
    const said = () => [t("staff.saved"), t("error.in_use")].filter((line) => root.textContent!.includes(line));
    const refusedDelete = async () => {
      press(root, t("staff.delete"));
      press(root, t("staff.delete_confirm"));
      await waitFor(() => expect(said()).toContain(t("error.in_use")));
    };
    await refusedDelete();
    type(title, "New title");
    expect(said()).toEqual([t("error.in_use")]);
    await save();
    expect(said()).toEqual([t("staff.saved")]);
    await refusedDelete();
    expect(said()).toEqual([t("error.in_use")]);
    const stored = served.answers[SAVE]!;
    let answer = () => {};
    served.answers[SAVE] = async (...asked) => {
      await new Promise<void>((resolve) => (answer = resolve));
      return stored(...asked);
    };
    type(title, "Newer title");
    press(root, t("staff.save"));
    expect(said()).toEqual([]);
    await refusedDelete();
    answer();
    await waitFor(() => expect(said()).toEqual([t("staff.saved")]));
  });

  it.each([
    ["a refused try", "staff.problem.try_it", "error.range_quota_full"], ["a failed export", "staff.export", "error.not_found"],
  ] as const)("drops the line of %s once a save is pressed", async (_what, action, line) => {
    const { root, title, save } = await opened(STORED, { "GET /api/allocations/": () => json([]), "POST /api/allocations/": () => refusal(409, "range_quota_full") });
    press(root, t(action));
    await waitFor(() => expect(root.querySelector(".editor-strip-danger")?.textContent).toBe(t(line)));
    type(title, "New title");
    await save();
    expect([...root.querySelectorAll(".editor-strip")].map((strip) => strip.textContent)).toEqual([t("staff.saved")]);
  });

  it("gives a problem as a file named by its number", async () => {
    const { root } = await opened(STORED, { "GET /api/staff/problems/12/export/": () => json({ problem: { title: "First round" } }) });
    const files = downloads();
    press(root, t("staff.export"));
    await waitFor(() => expect(files.map((file) => file.name)).toEqual(["problem-12.json"]));
    expect(JSON.parse(await files[0]!.text)).toEqual({ problem: { title: "First round" } });
  });

  it("says a problem of another wargame is not there, so no save files it under the wrong one", async () => {
    serve({ "GET /api/staff/problems/12/": () => json(STORED), "GET /api/bot-steps/": () => json([]), "GET /api/staff/wargames/": () => json([]) });
    const { container } = render(<ProblemEditor wargameId="w2" problemId={12} onSaved={() => undefined} onDeleted={() => undefined} />);
    await waitFor(() => expect(container.textContent).toContain(t("error.not_found")));
    expect(buttons(container, t("staff.save"))).toEqual([]);
  });
});

describe("an import", () => {
  function Import({ kind }: { kind: "problem" | "wargame" }) {
    const imports = useImports(() => undefined);
    return <>{kind === "problem" ? imports.problemsOf("w1") : imports.wargames}{imports.errors}</>;
  }

  it.each([
    ["problem", "not json", "not_a_problem_file"], ["problem", "[]", "not_a_problem_document"], ["problem", "3", "not_a_problem_document"], ["problem", "null", "not_a_problem_document"],
    ["wargame", "not json", "not_a_wargame_file"], ["wargame", `{"problem": {}}`, "not_a_wargame_document"],
  ] as const)("of a %s from a file with %s says %s and sends nothing", async (kind, text, code) => {
    const served = serve({});
    const { container } = render(<Import kind={kind} />);
    const input = container.querySelector("input")!;
    Object.defineProperty(input, "files", { value: [new File([text], "file.json")] });
    fireEvent.change(input);
    await waitFor(() => expect(container.textContent).toContain(tFor("error", code)));
    expect(served.calls).toEqual([]);
  });
});
