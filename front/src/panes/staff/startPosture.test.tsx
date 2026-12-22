import { cleanup, fireEvent, render } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { navigate } from "../../router";
import { errorLine, t } from "../../strings";
import { ProblemEditor } from "./ProblemEditor";

const OWN = 'alert http any any -> any any (msg:"own"; sid:9000001; rev:1;)\n';
const ADDED = `${OWN}alert http any any -> any any (msg:"added"; sid:9000002; rev:1;)\n`;
const HTTP = "/etc/nginx/defence/http.conf";
const SERVER = "/etc/nginx/defence/server.conf";
const CRS = "/etc/nginx/crs-setup.conf";
const OPENED = "/staff/wargames/w1?tab=problems&problem=12";
const LINE = { id: "w1", name: "First wargame", passed_version: 1, waf_files: [SERVER, HTTP, CRS], ids_rules: OWN };

interface Body { base_revision: number; problem: { published: boolean; title: string }; start_posture: unknown }

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function stored(start_posture: unknown, published = false) {
  return {
    problem: { id: 12, revision: 3, wargame: "w1", side: "defence", title: "Placeholder round", summary: "", body: "", published },
    round: { time_limit_s: 900, bot_steps: ["1"], missions: null },
    start_posture,
  };
}

function serve(held: ReturnType<typeof stored>, refusal?: unknown[]) {
  const sent: Body[] = [];
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url === "/api/staff/problems/12/" && init?.method === "PUT") {
      const body = JSON.parse(String(init.body)) as Body;
      sent.push(body);
      if (refusal) return json({ errors: refusal }, 400);
      return json({ ...held, problem: { ...held.problem, ...body.problem, revision: 3 + sent.length }, start_posture: body.start_posture });
    }
    if (url === "/api/staff/problems/12/") return json(held);
    if (url === "/api/staff/wargames/") return json([LINE]);
    if (url === "/api/bot-steps/") return json([{ id: "1" }]);
    return json([]);
  }));
  return sent;
}

async function opened() {
  history.replaceState(null, "", OPENED);
  const page = render(<ProblemEditor wargameId="w1" problemId={12} onSaved={() => undefined} onDeleted={() => undefined} />);
  await vi.waitFor(() => expect(page.container.textContent).toContain(t("staff.problem.start_posture")));
  await vi.waitFor(() => expect(page.container.querySelector(".loading")).toBeNull());
  const root = page.container;
  const button = (name: string) => [...root.querySelectorAll("button")].find((one) => one.textContent === name);
  return {
    root, button,
    press: (name: string) => fireEvent.click(button(name)!),
    editors: () => [...root.querySelectorAll<HTMLTextAreaElement>(".editor-text")],
    type: (label: string, value: string) => fireEvent.input(root.querySelector(`.editor-text[aria-label="${label}"]`)!, { target: { value } }),
  };
}

const EDIT = t("staff.problem.start_posture_edit");
const BACK = t("staff.problem.start_posture_own");
const SAVE = t("staff.save");
const RULES = t("pane.ids_rules");

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  history.replaceState(null, "", "/");
});

describe("a problem's WAF and IDS settings", () => {
  it("shows the rules and WAF state a round of the wargame starts with, read only, while the problem has none of its own", async () => {
    serve(stored(null));
    const page = await opened();
    expect(page.root.querySelector("pre.code")?.textContent).toBe(OWN.trimEnd());
    expect(page.root.textContent).toContain(t("staff.problem.start_waf"));
    expect(page.editors()).toEqual([]);
    expect(page.button(BACK)).toBeUndefined();
  });

  it("opens the wargame's own rules for editing, and counts nothing as unsaved until something differs from them", async () => {
    serve(stored(null));
    const asked = vi.fn(() => false);
    vi.stubGlobal("confirm", asked);
    const page = await opened();
    page.press(EDIT);
    expect(page.editors().map((one) => [one.getAttribute("aria-label"), one.value])).toEqual([[RULES, OWN], [SERVER, ""]]);
    expect(page.root.textContent).not.toContain(t("staff.problem.start_waf"));
    expect(page.button(SAVE)!.disabled).toBe(true);
    page.type(RULES, ADDED);
    expect(page.button(SAVE)!.disabled).toBe(false);
    navigate("/staff/users");
    expect(asked).toHaveBeenCalledWith(t("staff.unsaved"));
    expect(location.pathname + location.search).toBe(OPENED);
    page.type(RULES, OWN);
    expect(page.button(SAVE)!.disabled).toBe(true);
  });

  it("saves the changed rules and the filled WAF files with the problem in one request", async () => {
    const sent = serve(stored(null));
    const page = await opened();
    page.press(EDIT);
    page.type(RULES, ADDED);
    page.press("http.conf");
    page.type(HTTP, "limit_req_zone x;\n");
    page.press("server.conf");
    page.type(SERVER, "deny 192.0.2.1;\n");
    page.type(SERVER, "  \n");
    page.press(SAVE);
    await vi.waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toMatchObject({ base_revision: 3, start_posture: { suricata_rules: ADDED, waf_files: { [HTTP]: "limit_req_zone x;\n" } } });
    expect(sent[0]!.start_posture).toEqual({ suricata_rules: ADDED, waf_files: { [HTTP]: "limit_req_zone x;\n" } });
  });

  it("leaves the rules to the wargame when only a WAF file is changed, so a later version of the wargame reaches the problem", async () => {
    const sent = serve(stored(null));
    const page = await opened();
    page.press(EDIT);
    page.press("http.conf");
    page.type(HTTP, "limit_req_zone x;\n");
    page.press(SAVE);
    await vi.waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]!.start_posture).toEqual({ suricata_rules: "", waf_files: { [HTTP]: "limit_req_zone x;\n" } });
    await vi.waitFor(() => expect(page.root.textContent).toContain(t("staff.saved")));
    expect(page.editors()[0]!.value).toBe(OWN);
  });

  it("saves cleared rules as the wargame's own and shows them again, since a round starts with those", async () => {
    const sent = serve(stored({ suricata_rules: ADDED, waf_files: {} }));
    const page = await opened();
    page.type(RULES, "");
    page.press(SAVE);
    await vi.waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]!.start_posture).toBeNull();
    await vi.waitFor(() => expect(page.root.querySelector("pre.code")?.textContent).toBe(OWN.trimEnd()));
  });

  it("opens a problem's stored settings in the editors and puts the wargame's own back on the next save", async () => {
    const sent = serve(stored({ suricata_rules: ADDED, waf_files: { [HTTP]: "limit_req_zone x;\n" } }));
    const asked = vi.fn(() => false);
    vi.stubGlobal("confirm", asked);
    const page = await opened();
    expect(page.editors().map((one) => [one.getAttribute("aria-label"), one.value])).toEqual([[RULES, ADDED], [HTTP, "limit_req_zone x;\n"]]);
    page.press(BACK);
    expect(asked).not.toHaveBeenCalled();
    expect(page.root.querySelector("pre.code")?.textContent).toBe(OWN.trimEnd());
    page.press(SAVE);
    await vi.waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]!.start_posture).toBeNull();
  });

  it("stays on a stored WAF file whose text is cleared, so what is typed next is saved in that file", async () => {
    const sent = serve(stored({ suricata_rules: "", waf_files: { [HTTP]: "limit_req_zone x;\n", [CRS]: "SecAction x\n" } }));
    const page = await opened();
    page.type(HTTP, "");
    expect(page.editors()[1]!.getAttribute("aria-label")).toBe(HTTP);
    page.type(HTTP, "deny 192.0.2.1;\n");
    page.press(SAVE);
    await vi.waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]!.start_posture).toEqual({ suricata_rules: "", waf_files: { [HTTP]: "deny 192.0.2.1;\n", [CRS]: "SecAction x\n" } });
  });

  it("asks before the wargame's own settings replace what was typed and not saved", async () => {
    serve(stored(null));
    let answer = false;
    const asked = vi.fn(() => answer);
    vi.stubGlobal("confirm", asked);
    const page = await opened();
    page.press(EDIT);
    page.type(RULES, ADDED);
    page.press(BACK);
    expect(asked).toHaveBeenCalledWith(t("staff.unsaved"));
    expect(page.editors()[0]!.value).toBe(ADDED);
    answer = true;
    page.press(BACK);
    expect(page.editors()).toEqual([]);
  });

  it("shows a refused IDS rule under the rules and opens the refused WAF file, each at its line", async () => {
    const rule = { path: "start_posture.suricata_rules", code: "invalid", line: 2 };
    const file = { path: `start_posture.waf_files.${HTTP}`, code: "crs_refused", line: 5, params: { message: "refused" } };
    serve(stored({ suricata_rules: ADDED, waf_files: { [SERVER]: "y\n", [HTTP]: "x\n" } }), [rule, file]);
    const page = await opened();
    expect(page.root.querySelector(`.editor-text[aria-label="${HTTP}"]`)).toBeNull();
    page.type(RULES, `${OWN}broken\n`);
    page.press(SAVE);
    await vi.waitFor(() => expect(page.root.querySelectorAll(".editor.is-bad")).toHaveLength(2));
    const under = (label: string) => page.root.querySelector(`.editor-text[aria-label="${label}"]`)!.closest(".editor")!.nextElementSibling?.textContent;
    expect(under(RULES)).toBe(errorLine(rule));
    expect(under(HTTP)).toBe(errorLine(file));
    expect(errorLine(rule)).toContain("2번째 줄");
    expect([...page.root.querySelectorAll(".file-choice.is-bad")].map((one) => one.textContent)).toEqual(["http.conf"]);
    expect([...page.root.querySelectorAll(".error-path")].map((one) => one.textContent)).toEqual([
      `${t("staff.problem.start_posture")} / ${RULES}`, `${t("staff.problem.start_posture")} / ${t("pane.waf")} / ${HTTP}`]);
  });
});

describe("publishing from the head of the problem editor", () => {
  it("publishes a draft with its unsaved edits in one request, and takes it back the same way", async () => {
    const sent = serve(stored(null));
    const page = await opened();
    const head = () => page.root.querySelector(".editor-head")!;
    expect(head().textContent).toContain(t("staff.unpublished"));
    fireEvent.input(page.root.querySelector(".form-grid .span-2 input")!, { target: { value: "Edited title" } });
    page.press(t("staff.publish"));
    await vi.waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]!.problem).toMatchObject({ published: true, title: "Edited title" });
    await vi.waitFor(() => expect(page.button(t("staff.unpublish"))).toBeDefined());
    expect(head().textContent).not.toContain(t("staff.unpublished"));
    page.press(t("staff.unpublish"));
    await vi.waitFor(() => expect(sent).toHaveLength(2));
    expect(sent[1]!.problem.published).toBe(false);
    expect([...head().querySelectorAll("button")].map((one) => one.textContent)).toEqual(
      [t("staff.problem.try_it"), t("staff.export"), t("staff.delete"), t("staff.publish"), SAVE]);
  });

  it("keeps a draft a draft when its publishing was refused, so the next save does not publish it", async () => {
    const sent = serve(stored(null), [{ path: "problem.summary", code: "required" }]);
    const page = await opened();
    page.press(t("staff.publish"));
    await vi.waitFor(() => expect(page.root.textContent).toContain(t("staff.save_errors_title")));
    fireEvent.input(page.root.querySelector(".form-grid .span-2 input")!, { target: { value: "Edited title" } });
    page.press(SAVE);
    await vi.waitFor(() => expect(sent).toHaveLength(2));
    expect(sent.map((one) => one.problem.published)).toEqual([true, false]);
  });
});
