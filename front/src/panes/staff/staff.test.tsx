import { cleanup, fireEvent, render } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { navigate } from "../../router";
import { errorLine, t } from "../../strings";
import { LineList } from "../../ui";
import { fieldName } from "./document";
import { ProblemEditor } from "./ProblemEditor";
import { importRefusal, ImportErrors } from "./ProblemImport";
import { WargameCatalog } from "./WargameCatalog";
import { leftByAcceptance, leftByTests } from "./PostureList";

function json(body: unknown): Response {
  return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
}

const STORED = {
  problem: { id: 12, revision: 3, wargame: "board", side: "defence", title: "Placeholder round", summary: "", body: "", published: false },
  round: { matchups: ["def_vs_bot"], posture: null, probe_cases: [], objectives: [], benign_every_s: 60, time_limit_s: 900, bot_steps: [], cards: [] },
  start_posture: null,
};

function editorServer(validated: Array<Record<string, unknown>> = []) {
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url.startsWith("/api/staff/problems/validate/")) return json({ ok: validated.length === 0, errors: validated });
    if (url.startsWith("/api/staff/problems/12/")) return json(STORED);
    if (url.startsWith("/api/staff/wargames/")) return json([{ id: "board", title: "board", cards: [], objectives: [] }]);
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
    expect(fieldName("round.probe_cases[1]")).toBe(t("staff.field.nth", { field: t("staff.round.probe_cases"), n: 2 }));
    expect(fieldName("round.posture")).toBe(t("staff.problem.start_posture"));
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
    ["round.matchups", t("staff.round.matchups")],
    ["round.matchups[0]", t("staff.field.nth", { field: t("staff.round.matchups"), n: 1 })],
    ["round.posture", t("staff.problem.start_posture")],
    ["round.probe_cases", t("staff.round.probe_cases")],
    ["round.probe_cases[2]", t("staff.field.nth", { field: t("staff.round.probe_cases"), n: 3 })],
    ["round.objectives[0]", t("staff.field.nth", { field: t("staff.round.objectives"), n: 1 })],
    ["round.traffic", t("staff.round.traffic")],
    ["round.benign_every_s", t("staff.round.benign_every")],
    ["round.time_limit_s", t("staff.round.time_limit")],
    ["round.bot_steps", t("staff.round.bot_steps")],
    ["round.bot_steps[0]", t("staff.field.nth", { field: t("staff.round.bot_steps"), n: 1 })],
    ["round.cards", t("staff.round.cards")],
    ["round.cards[1]", t("staff.field.nth", { field: t("staff.round.cards"), n: 2 })],
    ["start_posture.name", `${t("staff.problem.start_posture")} · ${t("staff.posture.name")}`],
    ["start_posture.suricata_rules", `${t("staff.problem.start_posture")} · ${t("staff.engine.suricata")}`],
    ["start_posture.waf_files", `${t("staff.problem.start_posture")} · ${t("staff.engine.crs")}`],
    ["colour", `${t("staff.field.document")} · colour`],
    ["problem.colour", `${t("staff.field.problem")} · colour`],
    ["round.speed", `${t("staff.round.title")} · speed`],
    ["start_posture.owner", `${t("staff.problem.start_posture")} · owner`],
  ];

  it.each(labelled)("names %s in Korean", (path, label) => {
    expect(fieldName(path)).toBe(label);
  });

  it("never repeats the field's name in the message of an unknown value", () => {
    const repeated: Array<[string, string, string]> = [
      ["problem.wargame", "unknown_wargame", "워게임"],
      ["round.posture", "unknown_posture", "방어 설정"],
      ["round.traffic", "unknown_profile", "프로필"],
      ["round.objectives[0]", "unknown_objective", "목표"],
      ["round.cards[0]", "unknown_card", "카드"],
      ["round.probe_cases[0]", "unknown_case", "케이스"],
      ["round.matchups[0]", "matchup_not_allowed", "대전 방식"],
    ];
    for (const [path, code, noun] of repeated) {
      expect(fieldName(path)).toContain(noun);
      expect(errorLine({ path, code })).not.toContain(noun);
    }
  });

  it("shows a file with no round and an unknown wargame by Korean names with the wargames it may name", () => {
    const page = render(<ImportErrors errors={[
      { path: "problem.wargame", code: "unknown_wargame", params: { choices: ["board", "corp"] } },
      { path: "round", code: "required" },
    ]} />);
    const text = page.container.textContent ?? "";
    expect(text).toContain(`${t("col.wargame")} ${t("error.unknown_wargame")} ${t("error.choices", { choices: "board, corp" })}`);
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
    expect(text).toContain(`${t("staff.problem.start_posture")} · ${t("staff.engine.crs")} · http.conf`);
  });
});

describe("LineList", () => {
  it("disables the add button while the input is empty", () => {
    const page = render(<LineList lines={[]} removeLabel="x" onRemove={() => undefined} addLabel="add" placeholder="id" onAdd={() => undefined} />);
    expect(buttonNamed(page.container, "add").disabled).toBe(true);
    fireEvent.input(page.getByLabelText("id"), { target: { value: "case-one" } });
    expect(buttonNamed(page.container, "add").disabled).toBe(false);
  });

  it("shows the refusal and keeps the typed text when the add is refused", async () => {
    const added: string[] = [];
    const page = render(<LineList lines={[]} removeLabel="x" onRemove={() => undefined} addLabel="add" placeholder="id"
      onAdd={async (text) => { added.push(text); return "refused"; }} />);
    fireEvent.input(page.getByLabelText("id"), { target: { value: "no-such-case" } });
    fireEvent.click(buttonNamed(page.container, "add"));
    await vi.waitFor(() => expect(page.container.textContent).toContain("refused"));
    expect(added).toEqual(["no-such-case"]);
    expect((page.getByLabelText("id") as HTMLInputElement).value).toBe("no-such-case");
  });
});

describe("WargameCatalog", () => {
  it("lists the wargame's objectives and cases with their kind, probes and match string", () => {
    const wargame = {
      id: "board", objectives: [{ key: "board-auth-user-admin", name: "Admin taken", category: "Credential Access", difficulty: 4 }],
      cases: [
        { name: "board-sqli-search", title: "Search SQLi", malicious: true, tool_case: false, recorded: true, expect: "SQL" },
        { name: "board-normal-search", title: "Search", malicious: false, tool_case: false, recorded: false, expect: null },
      ],
    } as unknown as Parameters<typeof WargameCatalog>[0]["wargame"];
    const page = render(<WargameCatalog wargame={wargame} />);
    const text = page.container.textContent ?? "";
    expect(text).toContain("Admin taken");
    expect(text).toContain("Credential Access");
    expect(text).toContain(t("case_kind.benign"));
    expect(text).toContain(t("staff.catalog.recorded_yes"));
    expect(text).toContain("SQL");
  });
});

describe("ProblemEditor", () => {
  it("titles a refused save as a save that failed, and a check as a check", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.startsWith("/api/staff/problems/validate/")) return json({ ok: false, errors: [{ path: "problem.title", code: "required" }] });
      if (url === "/api/staff/problems/12/" && init?.method === "PUT") {
        return new Response(JSON.stringify({ errors: [{ path: "problem.title", code: "required" }] }), { status: 400, headers: { "Content-Type": "application/json" } });
      }
      if (url.startsWith("/api/staff/problems/12/")) return json(STORED);
      if (url.startsWith("/api/staff/wargames/")) return json([{ id: "board", title: "board", cards: [], objectives: [] }]);
      return json([]);
    }));
    const page = await editor();
    fireEvent.input(page.getByDisplayValue("Placeholder round"), { target: { value: "" } });
    fireEvent.click(buttonNamed(page.container, t("staff.save")));
    await vi.waitFor(() => expect(page.container.textContent).toContain(t("r18.staff.save_errors_title", { count: 1 })));
    expect(page.container.textContent).not.toContain(t("staff.errors_title", { count: 1 }));
    fireEvent.click(buttonNamed(page.container, t("common.validate")));
    await vi.waitFor(() => expect(page.container.textContent).toContain(t("staff.errors_title", { count: 1 })));
  });

  it("shows the start defence setting once", async () => {
    editorServer();
    const page = await editor();
    const labels = [...page.container.querySelectorAll(".field-label, .label")]
      .filter((node) => node.textContent?.trim() === t("staff.problem.start_posture"));
    expect(labels.length).toBe(1);
  });

  it("explains nothing under an empty attack case list and names each chosen case by its title", async () => {
    editorServer();
    const empty = await editor();
    expect(empty.container.textContent).not.toContain("비워 두면");
    cleanup();
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.startsWith("/api/staff/problems/12/")) return json({ ...STORED, round: { ...STORED.round, probe_cases: ["board-sqli-search"] } });
      if (url.startsWith("/api/staff/wargames/")) return json([{ id: "board", title: "board", cards: [], objectives: [], probe_cases: [{ name: "board-sqli-search", title: "Search SQLi" }] }]);
      return json([]);
    }));
    const chosen = await editor();
    await vi.waitFor(() => expect(chosen.container.textContent).toContain("Search SQLi · board-sqli-search"));
  });

  it("refuses an unknown case at add time with the server's message", async () => {
    editorServer([{ path: "round.probe_cases[0]", code: "unknown_case" }]);
    const page = await editor();
    fireEvent.input(page.getByLabelText(t("staff.round.case_placeholder")), { target: { value: "no-such-case" } });
    fireEvent.click(buttonNamed(page.container, t("staff.round.case_add")));
    await vi.waitFor(() => expect(page.container.textContent).toContain(t("error.unknown_case")));
    expect(page.container.querySelector(".case-line")).toBeNull();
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
    expect(leftByAcceptance({ name: "posture for Acceptance block everything board" })).toBe(true);
    expect(leftByAcceptance({ name: "board default" })).toBe(false);
    expect(leftByAcceptance({ name: "Cloud check board 방어 설정" })).toBe(true);
    expect(leftByAcceptance({ name: "Live corp bare address 방어 설정" })).toBe(true);
    expect(leftByAcceptance({ name: "봇 라운드 board 방어 설정" })).toBe(true);
    expect(leftByTests("Acceptance pvp board")).toBe(true);
    expect(leftByTests("게이트2 r10 새 문제 주소 점검")).toBe(true);
    expect(leftByTests("r15 URL 점검")).toBe(true);
    expect(leftByTests("커뮤니티 게시판 방어: Django SQL 인젝션 공격 대응")).toBe(false);
  });
});
