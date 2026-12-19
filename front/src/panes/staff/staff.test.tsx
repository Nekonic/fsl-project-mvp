import { cleanup, fireEvent, render } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { navigate } from "../../router";
import { errorLine, t } from "../../strings";
import { botStepLabel, built, draftOf, fieldName, minutesOf, secondsOf } from "./document";
import { ProblemEditor } from "./ProblemEditor";
import { importRefusal, ImportErrors } from "./ProblemImport";
import { leftByAcceptance, leftByTests } from "./PostureList";

function json(body: unknown): Response {
  return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
}

const STORED = {
  problem: { id: 12, revision: 3, wargame: "w1", side: "defence", title: "Placeholder round", summary: "", body: "", published: false },
  round: { posture: null, time_limit_s: 900, bot_steps: ["1"], missions: null },
  start_posture: null,
};

function editorServer() {
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url.startsWith("/api/staff/problems/12/")) return json(STORED);
    if (url.startsWith("/api/staff/wargames/")) return json([{ id: "w1", name: "First wargame" }]);
    if (url.startsWith("/api/bot-steps/")) return json([{ id: "1" }, { id: "2" }, { id: "3" }]);
    return json([]);
  }));
}

async function editor() {
  const page = render(<ProblemEditor problemId={12} onSaved={() => undefined} onDeleted={() => undefined} />);
  await vi.waitFor(() => expect(page.container.querySelector("input")).not.toBeNull());
  return page;
}

function buttonNamed(root: Element, name: string): HTMLButtonElement {
  const found = [...root.querySelectorAll("button")].find((button) => button.textContent === name);
  if (!found) throw new Error(`no button ${name}`);
  return found;
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  history.replaceState(null, "", "/");
});

describe("problem editor field names", () => {
  it("names a field in Korean rather than by its document path", () => {
    expect(fieldName("problem.title")).toBe(t("staff.problem.title"));
    expect(fieldName("round.bot_steps[1]")).toBe(t("staff.field.nth", { field: t("staff.round.bot_steps"), n: 2 }));
    expect(fieldName("round.posture")).toBe(t("staff.problem.start_posture"));
  });
});

describe("problem draft", () => {
  it("writes the time limit in minutes and stores it in seconds", () => {
    expect(minutesOf(900)).toBe("15");
    expect(minutesOf(null)).toBe("");
    expect(secondsOf("20")).toBe(1200);
    expect(secondsOf(" ")).toBeNull();
  });

  it("shows a stored limit that is not whole minutes as it is and keeps it when saved back", () => {
    expect(minutesOf(90)).toBe("1.5");
    expect(secondsOf(minutesOf(90))).toBe(90);
    expect(secondsOf(minutesOf(100))).toBe(100);
    expect(secondsOf("2.5")).toBe(150);
  });

  it("names the bot step after the seat the bot takes", () => {
    expect([botStepLabel("defence"), botStepLabel("attack"), botStepLabel("both")]).toEqual(
      ["staff.round.bot_step.attack", "staff.round.bot_step.defence", "staff.round.bot_steps"]);
  });

  it("keeps every stored bot level and sends mission steps only with an attack seat", () => {
    const steps = [{ key: "a", name: "Find the login", check: "request /accounts/login/" }];
    const draft = draftOf({ ...STORED, round: { ...STORED.round, bot_steps: ["1", "2", "3"], missions: steps } } as Parameters<typeof draftOf>[0]);
    expect(draft.round.bot_steps).toEqual(["1", "2", "3"]);
    expect(built(draft).round?.bot_steps).toEqual(["1", "2", "3"]);
    expect(built(draft).round?.missions).toBeNull();
    expect(built({ ...draft, problem: { ...draft.problem, side: "attack" } }).round?.missions).toEqual(steps);
    expect(built({ ...draft, problem: { ...draft.problem, side: "both" }, round: { ...draft.round, missions: [] } }).round?.missions).toBeNull();
  });
});

describe("every path a problem import can refuse", () => {
  const labelled: Array<[string, string]> = [
    ["problem", t("staff.field.problem")],
    ["round", t("staff.round.title")],
    ["start_posture", t("staff.problem.start_posture")],
    ["problem.wargame", t("col.wargame")],
    ["problem.side", t("staff.problem.side")],
    ["problem.title", t("staff.problem.title")],
    ["problem.summary", t("staff.problem.summary")],
    ["problem.body", t("staff.problem.body")],
    ["problem.published", t("staff.publish")],
    ["round.posture", t("staff.problem.start_posture")],
    ["round.missions", t("staff.round.missions")],
    ["round.time_limit_s", t("staff.round.time_limit")],
    ["round.bot_steps", t("staff.round.bot_steps")],
    ["round.bot_steps[0]", t("staff.field.nth", { field: t("staff.round.bot_steps"), n: 1 })],
    ["start_posture.name", `${t("staff.problem.start_posture")} / ${t("staff.posture.name")}`],
    ["start_posture.suricata_rules", `${t("staff.problem.start_posture")} / ${t("pane.ids_rules")}`],
    ["start_posture.waf_files", `${t("staff.problem.start_posture")} / ${t("pane.waf")}`],
    ["colour", `${t("staff.field.document")} / colour`],
    ["problem.colour", `${t("staff.field.problem")} / colour`],
    ["round.speed", `${t("staff.round.title")} / speed`],
    ["start_posture.owner", `${t("staff.problem.start_posture")} / owner`],
  ];

  it.each(labelled)("names %s in Korean", (path, label) => {
    expect(fieldName(path)).toBe(label);
  });

  it("never repeats the field's name in the message of an unknown value", () => {
    const repeated: Array<[string, string, string]> = [
      ["problem.wargame", "unknown_wargame", "워게임"],
      ["round.posture", "unknown_posture", "WAF와 IDS 설정"],
      ["round.bot_steps[0]", "unknown_step", "Agent 난이도"],
    ];
    for (const [path, code, noun] of repeated) {
      expect(fieldName(path)).toContain(noun);
      expect(errorLine({ path, code })).not.toContain(noun);
    }
  });

  it("shows a file with no round and an unknown wargame by Korean names with the wargames it may name", () => {
    const page = render(<ImportErrors errors={[
      { path: "problem.wargame", code: "unknown_wargame", params: { choices: ["w1", "w2"] } },
      { path: "round", code: "required" },
    ]} />);
    const text = page.container.textContent ?? "";
    expect(text).toContain(`${t("col.wargame")} ${t("error.unknown_wargame")} ${t("error.choices", { choices: "w1, w2" })}`);
    expect(text).toContain(`${t("staff.round.title")} ${t("error.required")}`);
    expect(text).not.toMatch(/\bround\b|problem\./);
  });
});

describe("problem import errors", () => {
  it("tells a JSON file that holds no single problem apart from a file that is not JSON, naming the file to pick", () => {
    expect(importRefusal(null)).toBe("not_a_problem_file");
    for (const parsed of [[], [{ problem: {} }], "text", 3, null]) {
      expect(importRefusal({ parsed })).toBe("not_a_problem_document");
      expect(errorLine({ path: "", code: importRefusal({ parsed }) ?? "" })).toContain("내보내기로 받은 문제 파일");
    }
    expect(importRefusal({ parsed: { problem: {} } })).toBeNull();
  });

  it("names each refused field in Korean and lists the values the server allows", () => {
    const page = render(<ImportErrors errors={[
      { path: "problem.side", code: "not_a_choice", params: { choices: ["attack", "defence"] } },
      { path: "start_posture.waf_files.http.conf", code: "crs_refused", line: 3, params: { message: "bad" } },
    ]} />);
    const text = page.container.textContent ?? "";
    expect(text).toContain(t("staff.problem.side"));
    expect(text).not.toContain("problem.side");
    expect(text).toContain(t("error.choices", { choices: "attack, defence" }));
    expect(text).toContain(`${t("staff.problem.start_posture")} / ${t("pane.waf")} / http.conf`);
  });
});

describe("ProblemEditor", () => {
  it("titles a refused save as a save that failed and offers no separate check", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/staff/problems/12/" && init?.method === "PUT") {
        return new Response(JSON.stringify({ errors: [{ path: "problem.title", code: "required" }] }), { status: 400, headers: { "Content-Type": "application/json" } });
      }
      if (url.startsWith("/api/staff/problems/12/")) return json(STORED);
      if (url.startsWith("/api/staff/wargames/")) return json([{ id: "w1", name: "First wargame" }]);
      return json([]);
    }));
    const page = await editor();
    fireEvent.input(page.getByDisplayValue("Placeholder round"), { target: { value: "" } });
    fireEvent.click(buttonNamed(page.container, t("staff.save")));
    await vi.waitFor(() => expect(page.container.textContent).toContain(t("staff.save_errors_title")));
    expect([...page.container.querySelectorAll("button")].map((button) => button.textContent)).not.toContain("검사");
  });

  it("refreshes only the start defence setting when it changed since it was read, keeping the problem's edits", async () => {
    const sent: Array<Record<string, any>> = [];
    const start = { name: "baseline", suricata_rules: "", waf_files: {}, revision: 1 };
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/staff/problems/12/" && init?.method === "PUT") {
        const body = JSON.parse(String(init.body));
        sent.push(body);
        return body.start_posture.revision === 1
          ? new Response(JSON.stringify({ errors: [{ path: "start_posture", code: "stale_revision", params: { current_revision: 2 } }] }),
            { status: 409, headers: { "Content-Type": "application/json" } })
          : json({ ...STORED, problem: { ...STORED.problem, ...body.problem, revision: 4 }, start_posture: body.start_posture });
      }
      if (url.startsWith("/api/staff/problems/12/")) return json({ ...STORED, start_posture: start });
      if (url.startsWith("/api/staff/postures/")) return json([{ id: 1, wargame: "w1", ...start, suricata_rules: "changed", revision: 2 }]);
      if (url.startsWith("/api/staff/wargames/")) return json([{ id: "w1", name: "First wargame" }]);
      if (url.startsWith("/api/bot-steps/")) return json([{ id: "1" }]);
      return json([]);
    }));
    const page = await editor();
    fireEvent.input(page.getByDisplayValue("Placeholder round"), { target: { value: "Retitled" } });
    fireEvent.click(buttonNamed(page.container, t("staff.save")));

    await vi.waitFor(() => expect(page.container.textContent).toContain(t("staff.problem.posture_stale")));
    expect(page.container.textContent).not.toContain(t("error.stale_revision"));
    fireEvent.click(buttonNamed(page.container, t("common.reload")));
    await vi.waitFor(() => expect(page.container.textContent).not.toContain(t("staff.problem.posture_stale")));
    fireEvent.click(buttonNamed(page.container, t("staff.save")));
    await vi.waitFor(() => expect(sent).toHaveLength(2));
    expect(sent[1]!.problem.title).toBe("Retitled");
    expect(sent[1]!.start_posture).toEqual({ name: "baseline", suricata_rules: "changed", waf_files: {}, revision: 2 });
  });

  it("shows the start defence setting once", async () => {
    editorServer();
    const page = await editor();
    const labels = [...page.container.querySelectorAll(".field-label, .label")]
      .filter((node) => node.textContent?.trim() === t("staff.problem.start_posture"));
    expect(labels.length).toBe(1);
  });

  it("labels the bot step by the seat the bot takes and offers mission steps only with an attack seat", async () => {
    editorServer();
    const page = await editor();
    const labels = () => [...page.container.querySelectorAll(".field-label, .label")].map((node) => node.textContent?.trim());
    expect(labels()).toContain(t("staff.round.bot_step.attack"));
    expect(labels()).not.toContain(t("staff.round.missions"));
    fireEvent.click(buttonNamed(page.container, t("side.attack")));
    expect(labels()).toContain(t("staff.round.bot_step.defence"));
    expect(labels()).toContain(t("staff.round.missions"));
    fireEvent.click(buttonNamed(page.container, t("staff.problem.seat_both")));
    expect(labels()).toContain(t("staff.round.bot_steps"));
    expect(page.getByDisplayValue("15")).toBeTruthy();
  });

  it("shows every level a stored problem offers checked and saves them in level order", async () => {
    const sent: Array<Record<string, any>> = [];
    const stored = { ...STORED, round: { ...STORED.round, bot_steps: ["1", "2", "3"] } };
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/staff/problems/12/" && init?.method === "PUT") {
        const body = JSON.parse(String(init.body));
        sent.push(body);
        return json({ ...stored, round: body.round, problem: { ...stored.problem, revision: 3 + sent.length } });
      }
      if (url.startsWith("/api/staff/problems/12/")) return json(stored);
      if (url.startsWith("/api/staff/wargames/")) return json([{ id: "w1", name: "First wargame" }]);
      if (url.startsWith("/api/bot-steps/")) return json([{ id: "1" }, { id: "2" }, { id: "3" }]);
      return json([]);
    }));
    const page = await editor();
    const level = (id: string) => [...page.container.querySelectorAll<HTMLLabelElement>("label.check")]
      .find((label) => label.textContent === t(`bot_step.${id}` as Parameters<typeof t>[0]))?.querySelector("input") as HTMLInputElement;
    await vi.waitFor(() => expect(level("3")).toBeTruthy());
    expect(["1", "2", "3"].map((id) => level(id).checked)).toEqual([true, true, true]);
    fireEvent.input(page.getByDisplayValue("Placeholder round"), { target: { value: "Retitled" } });
    fireEvent.click(buttonNamed(page.container, t("staff.save")));
    await vi.waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]!.round.bot_steps).toEqual(["1", "2", "3"]);
    fireEvent.click(level("1"));
    fireEvent.click(level("1"));
    fireEvent.click(level("2"));
    expect(["1", "2", "3"].map((id) => level(id).checked)).toEqual([true, false, true]);
    fireEvent.click(buttonNamed(page.container, t("staff.save")));
    await vi.waitFor(() => expect(sent).toHaveLength(2));
    expect(sent[1]!.round.bot_steps).toEqual(["1", "3"]);
  });

  it("keeps the time limit as typed, so 2 . 5 minutes saves 150 seconds", async () => {
    const sent: Array<Record<string, any>> = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/staff/problems/12/" && init?.method === "PUT") {
        const body = JSON.parse(String(init.body));
        sent.push(body);
        return json({ ...STORED, round: body.round });
      }
      if (url.startsWith("/api/staff/problems/12/")) return json(STORED);
      if (url.startsWith("/api/staff/wargames/")) return json([{ id: "w1", name: "First wargame" }]);
      if (url.startsWith("/api/bot-steps/")) return json([{ id: "1" }]);
      return json([]);
    }));
    const page = await editor();
    const field = page.getByDisplayValue("15") as HTMLInputElement;
    for (const typed of ["2", "2.", "2.5"]) {
      fireEvent.input(field, { target: { value: typed } });
      expect(field.value).toBe(typed);
    }
    fireEvent.click(buttonNamed(page.container, t("staff.save")));
    await vi.waitFor(() => expect(sent.length).toBe(1));
    expect(sent.map((body) => body.round.time_limit_s)).toEqual([150]);
    await vi.waitFor(() => expect(page.container.textContent).toContain(t("staff.saved")));
    expect(field.value).toBe("2.5");
  });

  it("shows a stored 90 seconds as 1.5 minutes and saves it back untouched as 90", async () => {
    const sent: Array<Record<string, any>> = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const stored = { ...STORED, round: { ...STORED.round, time_limit_s: 90 } };
      if (url === "/api/staff/problems/12/" && init?.method === "PUT") {
        sent.push(JSON.parse(String(init.body)));
        return json(stored);
      }
      if (url.startsWith("/api/staff/problems/12/")) return json(stored);
      if (url.startsWith("/api/staff/wargames/")) return json([{ id: "w1", name: "First wargame" }]);
      if (url.startsWith("/api/bot-steps/")) return json([{ id: "1" }]);
      return json([]);
    }));
    const page = await editor();
    expect(page.getByDisplayValue("1.5")).toBeTruthy();
    fireEvent.input(page.getByDisplayValue("Placeholder round"), { target: { value: "Changed" } });
    fireEvent.click(buttonNamed(page.container, t("staff.save")));
    await vi.waitFor(() => expect(sent.length).toBe(1));
    expect(sent.map((body) => body.round.time_limit_s)).toEqual([90]);
  });

  it("has no wargame default steps, no objective picker and no attack case picker", async () => {
    editorServer();
    const page = await editor();
    fireEvent.click(buttonNamed(page.container, t("side.attack")));
    const checkboxLabels = [...page.container.querySelectorAll("input[type=checkbox]")].map((box) => box.closest("label")?.textContent);
    expect(checkboxLabels).toEqual([t("bot_step.1"), t("bot_step.2"), t("bot_step.3")]);
    expect(page.container.querySelector("details")).toBeNull();
  });

  it("asks before leaving with unsaved edits and stays when the user declines", async () => {
    editorServer();
    history.replaceState(null, "", "/staff/problems/12");
    const page = await editor();
    const asked = vi.fn(() => false);
    vi.stubGlobal("confirm", asked);
    navigate("/staff/users");
    expect(asked).not.toHaveBeenCalled();
    history.replaceState(null, "", "/staff/problems/12");
    fireEvent.input(page.getByDisplayValue("Placeholder round"), { target: { value: "Changed" } });
    await vi.waitFor(() => expect(page.container.textContent).toContain("Changed"));
    navigate("/staff/users");
    expect(asked).toHaveBeenCalledWith(t("staff.unsaved"));
    expect(location.pathname).toBe("/staff/problems/12");
  });

  it("asks before the browser back button leaves unsaved edits and stays when the user declines", async () => {
    editorServer();
    history.replaceState(null, "", "/staff/problems");
    navigate("/staff/problems/12");
    const page = await editor();
    const asked = vi.fn(() => false);
    vi.stubGlobal("confirm", asked);
    fireEvent.input(page.getByDisplayValue("Placeholder round"), { target: { value: "Changed" } });
    await vi.waitFor(() => expect(page.container.textContent).toContain("Changed"));
    history.replaceState(null, "", "/staff/problems");
    window.dispatchEvent(new PopStateEvent("popstate"));
    expect(asked).toHaveBeenCalledWith(t("staff.unsaved"));
    expect(location.pathname).toBe("/staff/problems/12");
  });
});

describe("PostureList", () => {
  it("sets apart the postures the acceptance driver leaves behind", () => {
    expect(leftByAcceptance({ name: "posture for Acceptance block everything w1" })).toBe(true);
    expect(leftByAcceptance({ name: "w1 default" })).toBe(false);
    expect(leftByAcceptance({ name: "Cloud check w1 방어 설정" })).toBe(true);
    expect(leftByAcceptance({ name: "Live w2 bare address 방어 설정" })).toBe(true);
    expect(leftByAcceptance({ name: "봇 라운드 w1 방어 설정" })).toBe(true);
    expect(leftByTests("Acceptance pvp w1")).toBe(true);
    expect(leftByTests("게이트2 r10 새 문제 주소 점검")).toBe(true);
    expect(leftByTests("r15 URL 점검")).toBe(true);
    expect(leftByTests("커뮤니티 게시판 방어: Django SQL 인젝션 공격 대응")).toBe(false);
  });
});
