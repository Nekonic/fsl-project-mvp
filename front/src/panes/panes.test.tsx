import { RoundHeader } from "../console/RoundHeader";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { score } from "../../mock/fixtures/result";
import { clock } from "../format";
import { AsideDock } from "../console/AsideDock";
import { t, tFor, type StringKey } from "../strings";
import { ConfirmButton, KeptPane } from "../ui";
import { inLastMinute, opponentFacts, shownPhase, timeLeft } from "../console/RoundHeader";
import { FiredState } from "./AttackCases";
import { Brief } from "./Brief";
import { shellStateOf, TerminalDefence } from "./Terminal";
import { IdsRules } from "./IdsRules";
import { mistakeLines } from "./Mistakes";
import { fallenNames, lootClosedText } from "./Loot";
import { READABLE_TEXT_PX, asMap, nodeLabel, readableSizes, sharedScale, stylesOf, zoneCaption, type Palette } from "./Map";
import { readdirSync, readFileSync } from "node:fs";
import { objectiveLossLabel, Objectives, objectivesChanged } from "./Objectives";
import { Kibana, presetKibana } from "./Kibana";
import { benignTitles, caseColumns, linesByKind, rememberTest, RuleProblems, RuleTestSection, RuleTestTable, RUNNING_TEST_READ_EVERY_MS, Untested } from "./RuleBench";
import { reloadRuleVersions, RuleVersions, UNRECORDED_REREAD_MS, useRereadUntilRecorded, versionNoteKey } from "./RuleVersions";
import { judgeWaitText, Score, SCORE_PENDING_READ_EVERY_MS, ScoreReport, spentText } from "./Score";
import { objectiveNamesOf, wargameLabel } from "./staff/catalog";
import { objectiveLabel } from "./staff/RoundSetupEditor";
import { changedFiles, Waf } from "./Waf";
import { newestSpentFirst, Origins, SpentCard } from "./Origins";
import { framedPath, siteBase } from "./Site";
import { SiteFrame } from "../ui";

const objectives = [
  { key: "objective-a", name: "Objective A", state: "lost", seen: false, penalty: false },
  { key: "objective-b", name: "Objective B", state: "kept", seen: false, penalty: false },
];

function answering(body: unknown) {
  return vi.fn(async () => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } }));
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function roundDetailUrl(url: string): boolean {
  const parts = url.split("?")[0]!.split("/");
  return url.startsWith("/api/rounds/") && parts.length === 5;
}

function outcomeLine(section: StringKey): string[] {
  const line = [...document.querySelectorAll(".stats")].find((one) => one.querySelector(".stat-label")?.textContent === t(section));
  return line ? [...line.querySelectorAll(".stat")].map((one) => one.textContent ?? "") : [];
}

function summaryOf(attack: number[], probe: number[], benign: number[], requests: number[]) {
  const cases = ([count, refused, alerted, denied]: number[]) => ({ count: count!, refused: refused!, alerted: alerted!, denied: denied!, passed: count! - refused! - denied! });
  const [count, refused, denied, passed] = requests;
  return { attack_cases: cases(attack), tool_cases: cases([0, 0, 0, 0]), probe_cases: cases(probe), benign_cases: cases(benign), attacker_requests: { count: count!, refused: refused!, denied: denied!, passed: passed! } };
}

describe("Origins", () => {
  it("keeps each part of a lost IP's line whole, so a narrow card breaks between the parts and never inside one", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      const body = url.includes("/events/") ? { events: [], next: 0 } : {
        round: 8, phase: "running", objectives: [], takes_loot: false,
        origins: [{ id: "ru-1", label: "RU", ip: "5.188.10.10", spent_at: "2026-01-01T00:00:00Z", spent_by: "deny" }],
        remaining: { left: 1, total: 2, current: null },
      };
      return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
    }));
    render(<Origins round={8} side="attack" placement="aside-lead" />);
    const by = await screen.findByText("5.188.10.10");
    const parts = [...by.parentElement!.querySelectorAll(".spent-part")].map((one) => one.textContent);
    expect(parts).toEqual(["5.188.10.10", expect.stringMatching(/^\d\d:\d\d$/), "deny"]);
    expect(document.body.textContent).not.toMatch(/deny나 limit_req|deny에 걸림|자세히/);
  });
});

describe("next IP", () => {
  it("shows the handover at once and the new IP the moment the call answers (review r47 C7)", async () => {
    document.cookie = "cr_csrf=token";
    let answer: (value: Response) => void = () => undefined;
    const reply = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
    const first = { origin: { id: "ru-1", label: "RU", ip: "5.188.10.10" }, left: 2, total: 2, spent: [] };
    const second = { origin: { id: "br-1", label: "BR", ip: "181.8.0.10" }, left: 1, total: 2, spent: ["5.188.10.10"] };
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/origins/next/") && init?.method === "POST") return new Promise<Response>((resolve) => { answer = resolve; });
      if (url.includes("/events/")) return Promise.resolve(reply({ events: [], next: 0 }));
      return Promise.resolve(reply({ round: 9, phase: "running", objectives: [], takes_loot: false, origins: [], remaining: first }));
    }));
    render(<Origins round={9} side="attack" placement="aside-lead" />);
    await screen.findByText("5.188.10.10");
    fireEvent.click(screen.getByRole("button", { name: t("origins.next") }));
    fireEvent.click(await screen.findByRole("button", { name: t("origins.next_confirm") }));
    expect(await screen.findByText(t("origins.switching", { seconds: 0 }))).toBeTruthy();
    expect(screen.queryByText("5.188.10.10")).toBeNull();
    answer(reply({ origin: second.origin, remaining: second }));
    expect(await screen.findByText("181.8.0.10")).toBeTruthy();
  });
});

describe("lost IP list", () => {
  it("puts the latest lost IP first and caps the lead card to whole lines, under a title with no count", async () => {
    const lost = (ip: string, minute: number) => ({ id: ip, label: "RU", ip, spent_at: `2026-01-01T00:0${minute}:00Z`, spent_by: "deny" });
    const origins = [lost("5.188.10.10", 1), lost("181.8.0.10", 3), lost("177.54.0.10", 2)];
    expect(newestSpentFirst(origins as never).map((one) => one.ip)).toEqual(["181.8.0.10", "177.54.0.10", "5.188.10.10"]);
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const body = String(input).includes("/events/") ? { events: [], next: 0 } : { round: 8, phase: "running", objectives: [], takes_loot: false, origins, remaining: { left: 1, total: 4, current: null } };
      return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
    }));
    render(<Origins round={8} side="attack" placement="aside-lead" />);
    await screen.findByText("181.8.0.10");
    expect(document.querySelector(".spent-list.is-capped")).toBeTruthy();
    expect(screen.getByText(t("origins.spent"))).toBeTruthy();
  });
});

describe("lost IP list scroll", () => {
  it("brings the newest lost IP into view when one is added, so it never sits above the capped list's top (review r49 F3)", () => {
    const lost = (ip: string, minute: number) => ({ id: ip, label: "RU", ip, spent_at: `2026-01-01T00:0${minute}:00Z`, spent_by: "deny" });
    const state = (origins: unknown[]) => ({ round: 18, phase: "running", objectives: [], takes_loot: false, origins, remaining: { left: 1, total: 4, current: null } }) as never;
    const two = [lost("5.188.10.10", 1), lost("181.8.0.10", 2)];
    const view = render(<SpentCard state={state(two)} capped />);
    const list = document.querySelector<HTMLDivElement>(".spent-list.is-capped")!;
    list.scrollTop = 30;
    view.rerender(<SpentCard state={state([...two, lost("177.54.0.10", 3)])} capped />);
    expect(list.firstElementChild?.textContent).toContain("177.54.0.10");
    expect(list.scrollTop).toBe(0);
    const css = readFileSync(`${process.cwd()}/src/theme/components.css`, "utf-8");
    expect(css).toMatch(/\.spent-list\.is-capped \{[^}]*overflow-anchor: none;/);
  });
});

describe("Brief", () => {
  it("names the target site's address once, in the description card, and keeps the round bar to the opponent and the time left", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      const body = url.includes("/events/") ? { events: [], next: 0 } : {
        round: 8, phase: "running", matchup: "def_vs_bot", objectives: [], takes_loot: true, origins: [], remaining: { left: 1, total: 2, origin: { ip: "5.188.10.10", label: "RU" } },
        brief: { title: "Problem", summary: "", body: "" }, target: { public_url: "http://board.com/", hosts: ["board.com"] }, players: [],
      };
      return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
    }));
    render(<><RoundHeader round={8} side="attack" /><Origins round={8} side="attack" placement="aside-lead" /><Brief round={8} side="attack" placement="aside" /></>);
    expect(await screen.findByText(t("origins.current"))).toBeTruthy();
    await waitFor(() => expect(screen.getAllByText("http://board.com/").length).toBe(1));
    expect(screen.getByText("http://board.com/").closest(".roundbar")).toBeNull();
  });
});

describe("IdsRules buttons", () => {
  it("gives every button on the tab a name and shows no applied-versions table or 자세히 fold, which the side card and the problem text already cover", async () => {
    const versions = [1, 2, 3].map((version) => ({ version, applied_at: "2026-11-21T10:00:00Z", tested: version, same_as_tested: true, sha: `9be1c04f7a3d2e58a${version}`, source: "terminal" }));
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      const reply = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
      if (url.includes("/events/")) return reply({ events: [], next: 0 });
      if (url.endsWith("/versions/")) return reply(versions);
      if (url.endsWith("/defence/state/")) return reply({ phase: "running" });
      if (url.includes("/tests/")) return reply({ test: 3, running: false, ok: true, passed: true, failed_benign: [], untested_benign: [], denied_customers: [], mistake: null, errors: [], cases: [], untested: [], against_applied: [] });
      return reply({ text: "alert http any any -> any any (msg:\"one\"; sid:1000001;)\n", path: "/var/lib/suricata/rules/local.rules", version: 3, recorded: true, tested: 3 });
    }));
    render(<IdsRules round={57} side="defence" placement="main" />);
    await screen.findByText(t("rule_test.passed.ids"));
    expect(document.querySelectorAll("td button").length).toBe(0);
    expect(document.body.textContent).not.toContain(t("versions.title"));
    expect(document.querySelector("summary")).toBeNull();
    const nameless = [...document.querySelectorAll("button, summary")].filter((one) => !(one.textContent ?? "").trim() && !one.getAttribute("aria-label"));
    expect(nameless.map((one) => one.outerHTML)).toEqual([]);
  });
});

describe("TerminalDefence", () => {
  it("marks the box shown as pressed and keeps both shells open, so switching back and forth connects nothing again", async () => {
    const asked: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      asked.push(url);
      const body = url.includes("/events/") ? { events: [], next: 0 } : { phase: "running", ws_url: url.includes("/ids/") ? "about:blank#ids" : "about:blank#waf" };
      return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
    }));
    render(<TerminalDefence round={7} side="defence" placement="main" />);
    const waf = screen.getByRole("button", { name: t("terminal.switch.waf") });
    const ids = screen.getByRole("button", { name: t("terminal.switch.ids") });
    expect(waf.getAttribute("aria-pressed")).toBe("true");
    expect(ids.getAttribute("aria-pressed")).toBe("false");
    await waitFor(() => expect(document.querySelectorAll("iframe.term-frame").length).toBe(2));
    fireEvent.click(ids);
    fireEvent.click(waf);
    fireEvent.click(ids);
    expect(ids.getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByText(t("terminal.ids.title"))).toBeTruthy();
    const shown = [...document.querySelectorAll<HTMLIFrameElement>("iframe.term-frame")].filter((frame) => !frame.closest("[hidden]"));
    expect(shown.map((frame) => frame.getAttribute("src"))).toEqual(["about:blank#ids"]);
    expect(asked.filter((url) => url.includes("/terminal/")).length).toBe(2);
  });

  it("says the shell is closed when an ended round answers with no ws_url, and opens no frame", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const body = String(input).includes("/events/") ? { events: [], next: 0 } : { phase: "ended", ws_url: null, ssh: null };
      return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
    }));
    render(<TerminalDefence round={7} side="defence" placement="main" />);
    await waitFor(() => expect(screen.getAllByText(t("terminal.closed")).length).toBe(2));
    expect(document.querySelectorAll("iframe.term-frame").length).toBe(0);
  });
});

function docked(pane: import("preact").JSX.Element) {
  return <AsideDock side="defence" ids={["shown"]} render={() => pane} />;
}

describe("Objectives", () => {
  it("marks a taken objective 탈취됨 in red text and shows nothing beside one not taken, with no tally", async () => {
    vi.stubGlobal("fetch", answering({ objectives }));
    render(docked(<Objectives round={41} side="defence" placement="aside-lead" />));
    await waitFor(() => expect(screen.getByText("Objective A")).toBeTruthy());
    expect(document.querySelector(".card-head")?.textContent).toBe(t("pane.objectives"));
    expect(screen.getAllByText(t("objective.lost")).length).toBe(1);
    expect(screen.getByText(t("objective.lost")).classList.contains("tone-danger")).toBe(true);
    expect(screen.getByText(t("objective.lost")).closest(".badge")).toBeNull();
    expect(screen.getByText(t("objective.unseen"))).toBeTruthy();
    expect(document.body.textContent).not.toMatch(/\b(TP|FP|FN|TN)\b/);
  });

  it("shows the defender no IPs the attacker lost", async () => {
    const asked: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      asked.push(String(input));
      const body = String(input).endsWith("/defence/traffic/")
        ? { by_origin: [{ ip: "5.188.10.10", requests: 9, refused: 3, last_at: null, spent_by: "deny" }] }
        : String(input).includes("/events/") ? { events: [], next: 0 } : { objectives };
      return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
    }));
    render(docked(<Objectives round={47} side="defence" placement="aside-lead" />));
    await waitFor(() => expect(screen.getByText("Objective A")).toBeTruthy());
    expect(screen.queryByText(t("origins.spent"))).toBeNull();
    expect(document.body.textContent).not.toContain("5.188.10.10");
    expect(asked.some((url) => url.endsWith("/defence/traffic/"))).toBe(false);
  });

  it.each(["aside-lead", "aside", "main"] as const)("shows objectives lost to the defender's failure as such, with no detection mark, on the %s placement", async (placement) => {
    const penalties = [
      { key: "objective-a", name: "Objective A", state: "lost", seen: false, penalty: true },
      { key: "objective-b", name: "Objective B", state: "lost", seen: false, penalty: true },
      { key: "objective-c", name: "Objective C", state: "lost", seen: true, penalty: false },
    ];
    vi.stubGlobal("fetch", answering({ objectives: penalties }));
    render(placement === "main" ? <Objectives round={46} side="defence" placement={placement} /> : docked(<Objectives round={46} side="defence" placement={placement} />));
    await waitFor(() => expect(screen.getByText("Objective A")).toBeTruthy());
    expect(screen.getAllByText(t("objective.lost_by_penalty")).length).toBe(2);
    expect(screen.getAllByText(t("objective.lost")).length).toBe(1);
    expect(screen.queryByText(t("objective.unseen"))).toBeNull();
  });

  it("leaves out the detection and response columns and says why in one line when no objective fell", () => {
    const kept = [...score.objectives.lost, ...score.objectives.kept].map((objective) => ({ key: objective.key, name: objective.name }));
    render(<ScoreReport score={{ ...score, pending: false, objectives: { ...score.objectives, lost: [], kept } } as never} />);
    expect(screen.queryByRole("columnheader", { name: t("result.detected") })).toBeNull();
    expect(screen.queryByRole("columnheader", { name: t("result.responded") })).toBeNull();
    expect(document.body.textContent).not.toContain("매기지 않음");
  });

  it("labels a penalty loss with the same words the result page uses", () => {
    render(<ScoreReport score={{ ...score, pending: false, objectives: { ...score.objectives, lost: score.objectives.lost.map((objective) => ({ ...objective, penalty: true })) } } as never} />);
    expect(screen.getAllByText(objectiveLossLabel({ state: "lost", penalty: true }) ?? "").length).toBe(score.objectives.lost.length);
  });

  it("shows no 판정 대기 badge on a fallen objective until the final judge", async () => {
    vi.stubGlobal("fetch", answering({ objectives: [{ key: "a", name: "Objective A", state: "lost", seen: null }] }));
    render(<Objectives round={45} side="defence" placement="aside-lead" />);
    await waitFor(() => expect(screen.getByText("Objective A")).toBeTruthy());
    expect(screen.queryByText(t("mark.pending"))).toBeNull();
    expect(screen.queryByText(t("objective.unseen"))).toBeNull();
  });

  it("shows no tally before the round has its objectives", async () => {
    vi.stubGlobal("fetch", answering({ objectives: [] }));
    render(docked(<Objectives round={44} side="defence" placement="aside-lead" />));
    await waitFor(() => expect(screen.getAllByText(t("pane.objectives")).length).toBe(1));
    expect(document.body.textContent).not.toMatch(/달성/);
  });

  it("shows the Korean name of each objective without its key", async () => {
    vi.stubGlobal("fetch", answering({ objectives }));
    render(<Objectives round={43} side="defence" placement="main" />);
    await waitFor(() => expect(screen.getByText("Objective A")).toBeTruthy());
    expect(document.body.textContent).not.toContain("objective-a");
  });

  it("reads the objectives again when another pane says they changed", async () => {
    const fetched = answering({ objectives });
    vi.stubGlobal("fetch", fetched);
    render(<Objectives round={42} side="attack" placement="aside-lead" />);
    await waitFor(() => expect(screen.getByText("Objective A")).toBeTruthy());
    const reads = () => (fetched.mock.calls as unknown as Array<[RequestInfo | URL]>).filter(([url]) => String(url).endsWith("/attack/state/")).length;
    expect(reads()).toBe(1);
    objectivesChanged(42);
    await waitFor(() => expect(reads()).toBe(2));
  });

  it("shows the API's refusal in Korean", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ errors: [{ path: "", code: "not_a_player" }] }), { status: 403 })));
    render(<Objectives round={41} side="attack" placement="main" />);
    await waitFor(() => expect(screen.getByText(t("error.not_a_player"))).toBeTruthy());
  });
});

describe("Brief", () => {
  it("folds the round's problem body into the aside for either side and shows it as text with its line breaks", async () => {
    const body = "Situation line\nRules <i>line</i>";
    vi.stubGlobal("fetch", answering({ brief: { title: "Board problem", summary: "Short summary", body }, objectives }));
    const { container } = render(docked(<Brief round={44} side="defence" placement="aside" />));
    const shown = await screen.findByText((_, node) => node?.classList.contains("prose") === true && node.textContent === body);
    const head = container.querySelector(".card-head")?.textContent ?? "";
    expect(head).toContain(t("pane.brief"));
    expect(head).toContain("Board problem");
    expect(container.querySelector(".dock-body")?.contains(shown)).toBe(true);
    expect(container.querySelector("details")).toBeNull();
    expect(shown.querySelector("i")).toBeNull();
    expect(screen.getByText("Short summary")).toBeTruthy();
  });

  it("names the wargame in a pvp round, which has no problem, and not the 1:1 matchup", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      const body = url.endsWith("/rounds/45/") ? { round: 45, wargame: "board", matchup: "pvp" }
        : { matchup: "pvp", brief: { title: "Community board", summary: "", body: "" }, objectives };
      return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
    }));
    const { container } = render(docked(<Brief round={45} side="attack" placement="aside" />));
    expect(await screen.findByText(t("wargame.board"))).toBeTruthy();
    await waitFor(() => expect(container.querySelector(".card-head h2")?.textContent).toBe(t("pane.brief_pvp")));
    expect(screen.queryByText(t("matchup.pvp"))).toBeNull();
    expect(screen.queryByText("Community board")).toBeNull();
  });
});

function cellsOf(text: string): string[] {
  const row = screen.getByText(text).closest("tr");
  if (!row) throw new Error(`no row holds ${text}`);
  return [...row.querySelectorAll("td")].map((cell) => cell.textContent ?? "");
}

describe("Untested", () => {
  it("says a shared reason once above the cases it covers", () => {
    const untested = [1, 2, 3].map((n) => ({ case: `board-tool-${n}`, title: `도구 ${n}`, reason: n === 1 ? "tool_case" : "not_recorded" }));
    render(<Untested untested={untested as Parameters<typeof Untested>[0]["untested"]} />);
    expect(screen.getAllByText(tFor("rule_test.untested", "not_recorded"))).toHaveLength(1);
    expect(screen.queryByText(tFor("rule_test.untested", "tool_case"))).toBeNull();
    expect(screen.getByText("도구 1")).toBeTruthy();
  });
});

describe("benignTitles", () => {
  it("names failed and untested benign cases by their titles", () => {
    const result = { cases: [{ case: "corp-normal-home", title: "메인 페이지 방문" }], untested: [{ case: "corp-normal-signup", title: "회원가입", reason: "not_recorded" }] } as unknown as Parameters<typeof benignTitles>[0];
    expect(benignTitles(result, ["corp-normal-home", "corp-normal-signup", "corp-other"])).toBe("메인 페이지 방문, 회원가입, corp-other");
  });
});

describe("ConfirmButton", () => {
  it("stays armed however long the reader takes, and disarms on a press elsewhere or Escape", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const done = vi.fn();
    render(<><ConfirmButton confirm="확인" onConfirm={done}>반납</ConfirmButton><p>밖</p></>);
    fireEvent.click(screen.getByRole("button", { name: "반납" }));
    await vi.advanceTimersByTimeAsync(60_000);
    fireEvent.pointerDown(screen.getByRole("button", { name: "확인" }));
    fireEvent.click(screen.getByRole("button", { name: "확인" }));
    expect(done).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "반납" }));
    fireEvent.pointerDown(screen.getByText("밖"));
    expect(screen.getByRole("button", { name: "반납" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "반납" }));
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.getByRole("button", { name: "반납" })).toBeTruthy();
    expect(done).toHaveBeenCalledTimes(1);
    vi.useRealTimers();
  });
});

describe("KeptPane", () => {
  it("keeps a hidden pane laid out at full size so a frame in it is not torn down", () => {
    const shown = render(<KeptPane shown={false}><iframe title="kept" /></KeptPane>);
    const pane = shown.container.firstElementChild as HTMLElement;
    expect(pane.hasAttribute("hidden")).toBe(false);
    expect(pane.classList.contains("pane-kept")).toBe(true);
    shown.rerender(<KeptPane shown><iframe title="kept" /></KeptPane>);
    expect((shown.container.firstElementChild as HTMLElement).classList.contains("pane-kept")).toBe(false);
  });
});

describe("shellStateOf", () => {
  function frameWith(html: string, lines: string[] | null) {
    const page = document.implementation.createHTMLDocument("t");
    page.body.innerHTML = html;
    const term = lines === null ? undefined : { buffer: { active: { length: lines.length, getLine: (row: number) => ({ translateToString: () => lines[row] ?? "" }) } } };
    return { contentDocument: page, contentWindow: { term } } as unknown as HTMLIFrameElement;
  }

  it("waits until the shell has printed something, and sees a gateway refusal", () => {
    expect(shellStateOf(frameWith("<p>Loading</p>", null))).toBe("connecting");
    expect(shellStateOf(frameWith("<h1>503 Service Temporarily Unavailable</h1>", null))).toBe("refused");
    expect(shellStateOf(frameWith('<script>var e={574:1,509:2};</script>', null))).toBe("connecting");
    expect(shellStateOf(frameWith('<div class="xterm"></div>', ["", ""]))).toBe("connecting");
    expect(shellStateOf(frameWith('<div class="xterm"></div>', ["", "analyst@kali:~$ "]))).toBe("ready");
  });

  it("is not ready on typed keys echoed before the shell's prompt (review r55 S4)", () => {
    expect(shellStateOf(frameWith('<div class="xterm"></div>', ["cat /etc", ""]))).toBe("output");
    expect(shellStateOf(frameWith('<div class="xterm"></div>', ["┌──(kali㉿kali)-[~]", "└─$ "]))).toBe("ready");
  });
});

describe("FiredState", () => {
  const last = { at: "2026-01-01T00:00:00Z", status: null, run: 7, running: true, exit_code: null, stopped_by: null };
  it("shows a tool case running until its run ends, then how it ended", () => {
    const shown = render(<FiredState fired={last} refused={[403]} />);
    expect(shown.container.textContent).toBe(t("cases.tool_started"));
    shown.rerender(<FiredState fired={{ ...last, running: false, exit_code: 0 }} refused={[403]} />);
    expect(shown.container.textContent).toBe(t("cases.tool_ended"));
    shown.rerender(<FiredState fired={{ ...last, run: null, running: false, status: 403 }} refused={[403]} />);
    expect(shown.container.textContent).toBe("403");
    expect(shown.container.querySelector(".badge")).toBeNull();
  });

  it("says the platform stopped a tool because its origin was spent", () => {
    const shown = render(<FiredState fired={{ ...last, running: false, exit_code: 143, stopped_by: "origin_spent" }} refused={[403]} />);
    expect(shown.container.textContent).toBe(t("cases.tool_stopped.origin_spent"));
  });
});

describe("Score while the final judge is pending", () => {
  it("reads the score again until it is final", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    let reads = 0;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/events/")) return new Response(JSON.stringify({ events: [], next: 0 }), { status: 200, headers: { "Content-Type": "application/json" } });
      reads += 1;
      return new Response(JSON.stringify({ ...score, pending: reads < 2 }), { status: 200, headers: { "Content-Type": "application/json" } });
    }));
    render(<Score round={91} side="defence" placement="main" />);
    await waitFor(() => expect(reads).toBe(1));
    await vi.advanceTimersByTimeAsync(SCORE_PENDING_READ_EVERY_MS);
    await waitFor(() => expect(reads).toBe(2));
    await vi.advanceTimersByTimeAsync(SCORE_PENDING_READ_EVERY_MS * 2);
    expect(reads).toBe(2);
    vi.useRealTimers();
  });
});

describe("r24 objective cards and reason lines", () => {
  it("shows detection and response marks on the ended console's objective cards, in the result's words", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      const reply = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
      if (url.includes("/events/")) return reply({ events: [], next: 0 });
      if (url.includes("/score/")) return reply({ ...score, pending: false });
      return reply({ phase: "ended", objectives: [
        { key: "board-auth-user-partial", name: "Board accounts, partial", state: "lost", seen: true, penalty: false },
        { key: "board-auth-user-admin", name: "Board admin account", state: "kept", seen: null, penalty: false },
      ] });
    }));
    render(<Objectives round={950} side="defence" placement="aside-lead" />);
    const seconds = score.objectives.lost[0]!.response_seconds;
    expect(await screen.findByText(seconds === null ? t("r24.objective.responded", { mark: t("mark.yes") }) : t("r31.objective.responded_in", { mark: t("mark.yes"), seconds: String(seconds) }))).toBeTruthy();
    expect(screen.getByText(t("r24.objective.detected", { mark: t("mark.yes") }))).toBeTruthy();
    expect(t("r24.objective.detected", { mark: "O" })).toBe(`${t("result.detected")} O`);
    expect(t("r24.objective.responded", { mark: "X" })).toBe(`${t("result.responded")} X`);
  });

  it("asks for no score while the round runs", async () => {
    const urls: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      urls.push(url);
      const reply = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
      if (url.includes("/events/")) return reply({ events: [], next: 0 });
      return reply({ phase: "running", objectives: [{ key: "k", name: "Board accounts, partial", state: "lost", seen: true, penalty: false }] });
    }));
    render(<Objectives round={951} side="defence" placement="aside-lead" />);
    expect(await screen.findByText(t("objective.seen"))).toBeTruthy();
    expect(urls.some((url) => url.includes("/score/"))).toBe(false);
  });



});

describe("ScoreReport", () => {
  it("marks each objective taken or not with detection, response and response time, and shows no score, points or difficulty", () => {
    render(<ScoreReport score={score} />);
    expect(cellsOf("Board accounts, partial")).toEqual(["Board accounts, partial", t("mark.yes"), t("mark.yes"), t("mark.yes"), t("result.seconds", { seconds: "43" })]);
    expect(cellsOf("Board admin account")).toEqual(["Board admin account", "", "", "", ""]);
    expect(document.body.textContent).not.toContain("deny함");
    expect(document.body.textContent).not.toContain("대응 O인");
    expect(document.body.textContent).not.toContain("막았거나");
    expect(document.body.textContent).not.toMatch(/점수|\d점|난이도/);
    expect(document.body.textContent).not.toMatch(/정탐|미탐|오탐|정상 통과/);
  });

  it("keeps every mark column empty until the judge and counts down to it", () => {
    const judgeAt = new Date(Date.now() + 95_000).toISOString();
    render(<ScoreReport score={{ ...score, pending: true }} judgeAt={judgeAt} />);
    expect(cellsOf("Board accounts, partial")).toEqual(["Board accounts, partial", "", "", "", ""]);
    expect(document.body.textContent).not.toContain(t("mark.pending"));
    expect(document.body.textContent).toMatch(/판정까지 9[45]초/);
  });

  it("counts the seconds the judge has been running once its time has passed (review r53 W2)", () => {
    expect(judgeWaitText("2026-01-01T00:00:00Z", Date.parse("2026-01-01T00:00:10Z"))).toBe(t("r54.score.judging_for", { seconds: 10 }));
    expect(judgeWaitText("2026-01-01T00:00:00Z", Date.parse("2026-01-01T00:00:00.400Z"))).toBe(t("r54.score.judging_for", { seconds: 0 }));
    expect(judgeWaitText(null, 0)).toBe(t("score.pending"));
  });


  it("shows no detection mark for an objective lost under the penalty rule, which judged no detection", () => {
    const lost = [{ key: "board-auth-user-admin", name: "Board admin account", difficulty: 4, detected: false, responded: false, response_seconds: null, attributed_marker: null, penalty: true }];
    render(<ScoreReport score={{ ...score, objectives: { lost, kept: [], weighted: 4 } }} />);
    expect(cellsOf("Board admin account").slice(1, 3)).toEqual([t("objective.lost_by_penalty"), ""]);
  });







  it("keeps the objectives table with no reason line or penalty note under it, and no card title repeating its 목표 column", () => {
    const at = "2026-01-01T03:04:00Z";
    const base = { difficulty: 2, detected: true, responded: false, response_seconds: null, attributed_marker: null, window_actions: 2, window_origins: ["5.188.10.10"], detected_by: "SQLi", detected_by_rule: "942100" };
    const lost = [
      { ...base, key: "a", name: "A", penalty: false, missed: [{ why: "origin_spent_after_loss" as const, at, ip: "5.188.10.10", version: null, by: "deny" as const }] },
      { ...base, key: "b", name: "B", penalty: true },
    ];
    render(<ScoreReport score={{ ...score, pending: false, objectives: { lost, kept: [], weighted: 0 } } as never} />);
    expect(screen.getAllByText(t("result.objective")).length).toBe(1);
    expect(document.body.textContent).not.toContain("942100");
    expect(document.body.textContent).not.toContain("A:");
    expect(document.querySelector(".tone-muted, .tone-faint")).toBeNull();
  });

  it("names when and how each origin was lost in the origin table, and a hand-made switch as such", () => {
    expect(spentText({ spent_at: "2026-01-01T06:30:00Z", spent_by: "deny" })).toBe(`${clock("2026-01-01T06:30:00Z")} deny`);
    expect(spentText({ spent_at: "2026-01-01T06:30:00Z", spent_by: "player" })).toBe(`${clock("2026-01-01T06:30:00Z")} ${t("r23.result.spent_by.player")}`);
    expect(spentText({ spent_at: null, spent_by: null })).toBe("");
    const counts = { requests: 3, all_alerts: 1, alerted_requests: 1, rule_refused: 0, denied: 2, limited: 0 };
    render(<ScoreReport score={{ ...score, free_actions: { by_origin: [{ ip: "5.188.10.10", actions: 3, alerts: 1, refused: 2, cases: 0, case_alerts: 0, case_refused: 0, ...counts, spent_at: "2026-01-01T06:30:00Z", spent_by: "deny" }, { ip: "181.8.0.10", actions: 1, alerts: 0, refused: 0, cases: 0, case_alerts: 0, case_refused: 0, requests: 1, all_alerts: 0, alerted_requests: 0, rule_refused: 0, denied: 0, limited: 0 }] } }} />);
    expect(cellsOf("5.188.10.10")).toEqual(["5.188.10.10", "3", "1", "0", "2", `${clock("2026-01-01T06:30:00Z")} deny`]);
    expect(cellsOf("181.8.0.10")).toEqual(["181.8.0.10", "1", "0", "0", "0", ""]);
    expect(screen.getByText(t("r30.score.col.spent"))).toBeTruthy();
    expect(screen.queryByText(t("origins.spent"))).toBeNull();
  });

  it("shows a deny row as deny and counts each attacker request once: by the rules, by deny or passed (review r36 A1)", () => {
    const row = { malicious: true, alerted: false, refused: false, corroborated: null, recorded_run: false, kind: "probe" as const, alerts: [] };
    render(<RuleTestSection engine="waf" stale={false} result={{
      test: 731, ok: true, passed: true, failed_benign: [], untested_benign: [], denied_customers: [], errors: [], untested: [], against_applied: [],
      cases: [{ ...row, case: "a", title: "attack a", sent: true, refused: true, denied: true }, { ...row, case: "p", title: "probe p", sent: false, refused: true }],
      attack_cases: { count: 1, refused: 0, alerted: 0, denied: 1, passed: 0 },
      probe_cases: { count: 1, refused: 1, alerted: 0, denied: 0, passed: 0 },
      summary: summaryOf([1, 0, 0, 1], [1, 1, 0, 0], [0, 0, 0, 0], [7, 1, 4, 2]),
      attacker_requests: { count: 7, replayed: 3, refused: 1, tool_runs: 3, origin_denied: 4, passed: 2, passed_requests: [{ method: "GET", host: "board.com", path: "/board/", count: 2 }] },
    } as never} />);
    const caseTable = screen.getByText("probe p").closest("table")!;
    const badges = [...caseTable.querySelectorAll(".badges > span")].map((one) => one.textContent);
    expect(badges.filter((one) => one === t("r30.rule_test.deny"))).toHaveLength(1);
    expect(badges).not.toContain(t("rule_test.missed"));
    const of = (section: StringKey, total: string, refused: string, denied: string, passedKey: StringKey, passed: string) => [
      `${t(section)}${t("r30.rule_test.count.denied_value", { count: total })}`, `${t("rule_test.refused")}${refused}`,
      `${t("r30.rule_test.deny")}${denied}`, `${t(passedKey)}${passed}`];
    expect(outcomeLine("case_kind.attack")).toEqual(of("case_kind.attack", "1", "0", "1", "rule_test.missed", "0"));
    expect(outcomeLine("r25.case_kind.probe")).toEqual(of("r25.case_kind.probe", "1", "1", "0", "rule_test.missed", "0"));
    expect(outcomeLine("r40.rule_test.section.attacker")).toEqual(of("r40.rule_test.section.attacker", "7", "1", "4", "rule_test.missed", "2"));
    expect(document.body.textContent).not.toMatch(/\d\/\d/);
    expect(screen.getByText("GET board.com/board/")).toBeTruthy();
    expect(document.body.textContent).not.toContain("다시 보내지 않습니다");
  });






  it("counts the tool runs in the rule test summary beside the other sections (review r41 B6)", () => {
    render(<RuleTestSection engine="waf" stale={false} result={{
      test: 732, ok: true, passed: true, failed_benign: [], untested_benign: [], denied_customers: [], errors: [], untested: [], against_applied: [], cases: [],
      summary: { ...summaryOf([0, 0, 0, 0], [6, 0, 6, 0], [9, 0, 0, 0], [0, 0, 0, 0]), tool_runs: { count: 2, denied: 1, untested: 1 } },
      untested_tools: [{ tool: "sqlmap", runs: 1, denied: 1 }, { tool: "nikto", runs: 1, denied: 0 }],
    } as never} />);
    expect(outcomeLine("r42.rule_test.section.tool_runs")).toEqual([
      `${t("r42.rule_test.section.tool_runs")}${t("r42.rule_test.run_count", { count: "2" })}`, `${t("r30.rule_test.deny")}1`, `${t("rule_test.untested")}1`]);
  });

  it("titles the free actions per origin, and leaves the table out when no origin sent anything (review r41 B4)", () => {
    const by_origin = [{ ip: "5.188.10.10", actions: 1, alerts: 0, refused: 0, cases: 0, case_alerts: 0, case_refused: 0, requests: 1, all_alerts: 0, alerted_requests: 0, rule_refused: 0, denied: 0, limited: 0 }];
    const { unmount } = render(<ScoreReport score={{ ...score, free_actions: { by_origin } }} />);
    expect(screen.getByText(t("result.free_title"))).toBeTruthy();
    unmount();
    render(<ScoreReport score={{ ...score, free_actions: { by_origin: [] } }} />);
    expect(screen.queryByText(t("result.free_title"))).toBeNull();
  });

  it("prints each origin's requests, alerts and refusals as the platform counts them, so a round with only case runs is no empty table", () => {
    const by_origin = [{ ip: "5.188.10.10", actions: 0, alerts: 0, refused: 0, cases: 4, case_alerts: 3, case_refused: 2, requests: 4, all_alerts: 3, alerted_requests: 3, rule_refused: 2, denied: 0, limited: 0 }];
    render(<ScoreReport score={{ ...score, free_actions: { by_origin } }} />);
    expect(document.querySelector(".empty")).toBeNull();
    expect(cellsOf("5.188.10.10").slice(1)).toEqual(["4", "3", "2", "0", ""]);
  });

  it("leaves an older record's request and refusal cells empty rather than guessing them", () => {
    const by_origin = [{ ip: "5.188.10.10", actions: 2, alerts: 1, refused: 1, cases: 0, case_alerts: 0, case_refused: 0, requests: null, all_alerts: 1, rule_refused: null, denied: null, limited: null }];
    render(<ScoreReport score={{ ...score, free_actions: { by_origin } }} />);
    expect(cellsOf("5.188.10.10").slice(1)).toEqual(["", "", "", "", ""]);
  });

  it("adds a limit_req column only when some origin was refused by limit_req", () => {
    const by_origin = [{ ip: "5.188.10.10", actions: 2, alerts: 0, refused: 3, cases: 0, case_alerts: 0, case_refused: 0, requests: 9, all_alerts: 0, alerted_requests: 0, rule_refused: 0, denied: 0, limited: 3 }];
    render(<ScoreReport score={{ ...score, free_actions: { by_origin } }} />);
    expect(screen.getByRole("columnheader", { name: t("r40.result.limited") })).toBeTruthy();
    expect(cellsOf("5.188.10.10").slice(1)).toEqual(["9", "0", "0", "0", "3", ""]);
  });


  it("counts the requests per origin", () => {
    render(<ScoreReport score={score} />);
    expect(screen.getByRole("columnheader", { name: t("r40.result.requests") })).toBeTruthy();
    expect(cellsOf("5.188.10.10")[1]).toBe("998");
    expect(cellsOf("181.8.0.10")[1]).toBe("12");
    expect(document.body.textContent).not.toContain("one_case_one_decision");
  });
});

describe("free actions labels", () => {
  it("names the refusals in the rule test's words: by the rules apart from deny (review r39 2.2, 2.3)", () => {
    render(<ScoreReport score={score} />);
    expect(t("r40.result.requests")).toBe(t("r32.debrief.fact.requests"));
    expect(t("r40.result.rule_refused")).toBe(t("rule_test.refused"));
    expect(t("r40.result.rule_refused")).toBe(t("r32.debrief.fact.blocked"));
    expect(t("r40.result.denied")).toBe(t("r30.rule_test.deny"));
    expect(t("r40.debrief.fact.denied")).toBe(t("r30.rule_test.deny"));
    expect(screen.getByRole("columnheader", { name: t("r40.result.rule_refused") })).toBeTruthy();
    expect(screen.getByRole("columnheader", { name: t("r40.result.denied") })).toBeTruthy();
    expect(screen.queryByRole("columnheader", { name: t("r40.result.limited") })).toBeNull();
  });
});

describe("Loot results", () => {
  it("names every objective that fell, and the one objective when the answer predates the list", () => {
    const admin = { key: "board-auth-user-admin", name: "Board admin account" };
    const partial = { key: "board-auth-user-partial", name: "Board accounts, partial" };
    expect(fallenNames({ objective: admin, objectives: [admin, partial] })).toEqual(["Board admin account", "Board accounts, partial"]);
    expect(fallenNames({ objective: admin })).toEqual(["Board admin account"]);
    expect(fallenNames({ objective: null, objectives: [] })).toEqual([]);
  });
});

describe("Map labels", () => {
  it("names zones and devices through the string table", () => {
    expect(zoneCaption({ id: "board", caption: "database", owner: "board", subnet: "172.18.0.0/24", box: [0, 0, 1, 1] })).toBe(`${t("topology.zone.database", { owner: "board" })} 172.18.0.0/24`);
    expect(nodeLabel({ id: "router", kind: "router", name: "router" })).toBe(t("topology.name.router"));
    expect(nodeLabel({ id: "board.com", kind: "server", name: "board.com" })).toBe("board.com");
    expect(nodeLabel({ id: "a", kind: "address", text: "10.0.0.1", more: 2 })).toBe(t("topology.address_more", { address: "10.0.0.1", more: 2 }));
  });
});

describe("Map sizes", () => {
  it("takes the map's sizes from the style file and declares every map token it reads", () => {
    const tokens = readFileSync("src/theme/tokens.css", "utf-8");
    const read = new Set(readFileSync("src/panes/Map.tsx", "utf-8").match(/--map-[\w-]+/g));
    for (const file of readdirSync("src/panes/map-symbols").filter((name) => name.endsWith(".svg"))) {
      const svg = readFileSync(`src/panes/map-symbols/${file}`, "utf-8");
      expect(svg).not.toMatch(/stroke-width(="|:)\d/);
      for (const name of svg.match(/--map-[\w-]+/g) ?? []) read.add(name);
    }
    expect([...read].filter((name) => !tokens.includes(`${name}:`))).toEqual([]);
    const palette = { symbolSize: 97, linkWidth: 89, litWidth: 83, labelGap: 7 } as unknown as Palette;
    const rules = stylesOf(palette) as unknown as Array<{ selector: string; style: Record<string, unknown> }>;
    const rule = (selector: string) => rules.find((one) => one.selector === selector)?.style ?? {};
    expect(rule("node.device, node.switch").width).toBe(97);
    expect(rule("edge").width).toBe(89);
    expect(rule("edge.lit")).toMatchObject({ width: 83 });
    expect(rules.filter((one) => "line-style" in one.style || "line-dash-pattern" in one.style)).toEqual([]);
    expect(readFileSync("src/panes/Map.tsx", "utf-8")).not.toMatch(/setInterval|line-dash-offset/);
    expect(rule('node.device[side = "above"]')["text-margin-y"]).toBe(-7);
  });

  it("shows no address between Kali and the router, so no address there is read as the attacker's origin", () => {
    const map = { zones: [], edges: [], nodes: [{ id: "kali", kind: "kali", name: "kali" }, { id: "address:kali:switch:internet", kind: "address", text: "5.188.10.10" },
      { id: "address:router:switch:internet", kind: "address", text: "121.134.88.42" }, { id: "address:router:switch:dmz", kind: "address", text: "10.30.0.1" }] };
    expect(asMap(map)!.nodes.map((node) => node.id)).toEqual(["kali", "address:router:switch:dmz"]);
  });

  it("keeps every map label at least 12px on screen however far the map is zoomed out", () => {
    const palette = { text: 14, zoneText: 13, addressText: 12 };
    expect(readableSizes(palette, 1)).toEqual(palette);
    const far = readableSizes(palette, 0.5);
    for (const size of Object.values(far)) expect(size * 0.5).toBeGreaterThanOrEqual(READABLE_TEXT_PX);
    expect(READABLE_TEXT_PX).toBeGreaterThanOrEqual(12);
  });
});

describe("Kibana preset", () => {
  it("marks Kibana's first-run callouts seen and forgets the last search", () => {
    const kept = new Map<string, string>();
    const store = {
      setItem: (key: string, value: string) => void kept.set(key, value),
      getItem: (key: string) => kept.get(key) ?? null,
      removeItem: (key: string) => void kept.delete(key),
    } as unknown as Storage;
    store.setItem("discover:searchText", "left over");
    presetKibana(store);
    expect(kept.size).toBeGreaterThan(0);
    expect([...kept.values()].every((value) => value === "true")).toBe(true);
    expect(store.getItem("discover:searchText")).toBeNull();
  });

  it.each([["ended", 0], ["running", 1]])("asks for the Kibana space only while the round has not ended (%s)", async (phase, asked) => {
    const urls: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      urls.push(url);
      const reply = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
      if (url.includes("/events/")) return reply({ events: [], next: 0 });
      if (url.includes("/defence/state/") || roundDetailUrl(url)) return reply({ phase });
      return reply({ space_url: "/kibana/s/r7/app/discover" });
    }));
    render(<Kibana round={7} side="defence" placement="main" />);
    await waitFor(() => expect(urls.some(roundDetailUrl)).toBe(true));
    await new Promise((done) => setTimeout(done, 50));
    expect(urls.filter((url) => url.includes("/defence/kibana/")).length).toBe(asked);
  });
});

describe("Waf", () => {
  const HTTP = "/etc/waf/http.conf";
  const SETUP = "/etc/waf/crs-setup.conf";

  function wafAnswering(recorded: boolean) {
    const sent: Array<{ url: string; body: unknown }> = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (/\/api\/rounds\/\d+\/$/.test(url)) return new Response(JSON.stringify({ phase: "running" }), { status: 200, headers: { "Content-Type": "application/json" } });
      const reply = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
      if (init?.method === "POST") {
        sent.push({ url, body: JSON.parse(String(init.body)) });
        return reply({ ok: true, errors: [] });
      }
      if (url.includes("/events/")) return reply({ events: [], next: 0 });
      if (url.endsWith("/waf/versions/")) {
        return reply([{ version: 2, applied_at: "2026-11-21T10:00:00Z", tested: null, same_as_tested: false, sha: "9be1c04f7a3d2e58aa", source: "terminal" }]);
      }
      return reply({ files: [{ path: SETUP, text: "deny all;\n" }, { path: HTTP, text: "" }], sha: "9be1c04f7a3d2e58aa", version: 2, recorded });
    }));
    return sent;
  }

  it("shows the current text of each file with no applied-versions table, and checks only the changed file", async () => {
    document.cookie = "cr_csrf=token";
    const sent = wafAnswering(true);
    render(<Waf round={7} side="defence" placement="main" />);

    const editor = await screen.findByLabelText("crs-setup.conf");
    expect((editor as HTMLTextAreaElement).value).toBe("deny all;\n");
    expect(screen.queryByText(t("versions.source.terminal"))).toBeNull();
    expect(screen.queryByText(t("versions.title"))).toBeNull();
    expect(document.querySelector(".pane-meta")).toBeNull();
    expect(screen.queryByText(t("waf.not_running"))).toBeNull();

    fireEvent.input(editor, { target: { value: "deny 203.0.113.9;\n" } });
    fireEvent.click(screen.getByText(t("rules.check")));

    await waitFor(() => expect(sent.length).toBe(1));
    expect(sent[0]?.url).toContain("/api/rounds/7/defence/waf/check/");
    expect(sent[0]?.body).toEqual({ files: { [SETUP]: "deny 203.0.113.9;\n" } });
  });

  it("brings the check's answer into view after an edit far down the file (review r47 C6)", async () => {
    document.cookie = "cr_csrf=token";
    wafAnswering(true);
    const scrolled: Element[] = [];
    const was = Element.prototype.scrollIntoView;
    Element.prototype.scrollIntoView = function scrolledTo(this: Element) { scrolled.push(this); };
    try {
      render(<Waf round={7} side="defence" placement="main" />);
      fireEvent.input(await screen.findByLabelText("crs-setup.conf"), { target: { value: "deny 203.0.113.9;\n" } });
      fireEvent.click(screen.getByText(t("rules.check")));
      await waitFor(() => expect(screen.getByText(t("rules.check_ok"))).toBeTruthy());
      await waitFor(() => expect(scrolled.some((element) => element.classList.contains("outcome-anchor"))).toBe(true));
    } finally {
      Element.prototype.scrollIntoView = was;
    }
  });

  it.each([true, false])("offers apply only after a test of the edited files passed (passed: %s)", async (passed) => {
    document.cookie = "cr_csrf=token";
    wafAnswering(true);
    const answered = vi.mocked(fetch).getMockImplementation()!;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (init?.method === "POST" && String(input).endsWith("/waf/test/")) {
        return new Response(JSON.stringify({ test: 5, ok: true, passed, failed_benign: passed ? [] : ["board-normal-search"], untested_benign: [], errors: [], cases: [], untested: [], against_applied: [] }), { status: 200, headers: { "Content-Type": "application/json" } });
      }
      return answered(input, init);
    }));
    render(<Waf round={7} side="defence" placement="main" />);

    fireEvent.input(await screen.findByLabelText("crs-setup.conf"), { target: { value: "deny 203.0.113.9;\n" } });
    const apply = screen.getByText(t("rules.apply")).closest("button")!;
    expect(apply.disabled).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: t("rules.test") }));

    if (passed) await waitFor(() => expect(screen.getByText(t("rule_test.passed.waf"))).toBeTruthy());
    else await waitFor(() => expect(screen.getByText(t("rule_test.failed_benign.waf", { count: 1 }))).toBeTruthy());
    expect(apply.disabled).toBe(!passed);
  });

  it("keeps unapplied edits per round across a reload and drops them once the live version moved on", async () => {
    document.cookie = "cr_csrf=token";
    localStorage.clear();
    wafAnswering(true);
    const first = render(<Waf round={8} side="defence" placement="main" />);
    fireEvent.input(await screen.findByLabelText("crs-setup.conf"), { target: { value: "deny 203.0.113.9;\n" } });
    first.unmount();

    render(<Waf round={8} side="defence" placement="main" />);
    expect(((await screen.findByLabelText("crs-setup.conf")) as HTMLTextAreaElement).value).toBe("deny 203.0.113.9;\n");
    cleanup();

    render(<Waf round={9} side="defence" placement="main" />);
    expect(((await screen.findByLabelText("crs-setup.conf")) as HTMLTextAreaElement).value).toBe("deny all;\n");
    cleanup();

    localStorage.setItem("cr.waf_draft.8", JSON.stringify({ base: 1, files: { [SETUP]: "deny 203.0.113.9;\n" } }));
    render(<Waf round={8} side="defence" placement="main" />);
    expect(((await screen.findByLabelText("crs-setup.conf")) as HTMLTextAreaElement).value).toBe("deny all;\n");
  });

  it("restores the passing test of a kept draft so it can be applied after a reload", async () => {
    document.cookie = "cr_csrf=token";
    localStorage.clear();
    const draft = { [SETUP]: "deny 203.0.113.9;\n", [HTTP]: "" };
    localStorage.setItem("cr.waf_draft.10", JSON.stringify({ base: 2, files: { [SETUP]: "deny 203.0.113.9;\n" } }));
    rememberTest(10, "waf", JSON.stringify(Object.entries(draft).sort(([one], [other]) => one.localeCompare(other))), 11);
    wafAnswering(true);
    const answered = vi.mocked(fetch).getMockImplementation()!;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input).endsWith("/waf/tests/11/")) {
        return new Response(JSON.stringify({ test: 11, ok: true, passed: true, failed_benign: [], untested_benign: [], errors: [], cases: [], untested: [], against_applied: [] }), { status: 200, headers: { "Content-Type": "application/json" } });
      }
      return answered(input, init);
    }));
    render(<Waf round={10} side="defence" placement="main" />);

    expect(await screen.findByText(t("rule_test.passed.waf"))).toBeTruthy();
    await waitFor(() => expect((screen.getByText(t("rules.apply")).closest("button") as HTMLButtonElement).disabled).toBe(false));
  });

  it("keeps the editor with the applied files, and no sentence, old mode notice or edited mark, between an apply and the fresh read of the WAF (review r49 F8)", async () => {
    document.cookie = "cr_csrf=token";
    localStorage.clear();
    wafAnswering(true);
    const answered = vi.mocked(fetch).getMockImplementation()!;
    let applied = false;
    let landFresh: () => void = () => undefined;
    const fresh = new Promise<void>((resolve) => { landFresh = resolve; });
    const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (/\/api\/rounds\/\d+\/$/.test(url)) return new Response(JSON.stringify({ phase: "running" }), { status: 200, headers: { "Content-Type": "application/json" } });
      if (init?.method === "POST" && url.endsWith("/waf/test/")) {
        return json({ test: 5, ok: true, passed: true, failed_benign: [], untested_benign: [], errors: [], cases: [], untested: [], against_applied: [] });
      }
      if (init?.method === "POST" && url.endsWith("/waf/apply/")) {
        applied = true;
        return json({ version: 3, applied_at: "2026-11-21T10:05:00Z", same_as_tested: true, sha: "c0ffee00c0ffee00aa" });
      }
      if (applied && url.endsWith("/defence/waf/")) {
        await fresh;
        return json({ files: [{ path: SETUP, text: "deny 203.0.113.7;\n" }, { path: HTTP, text: "" }], sha: "c0ffee00c0ffee00aa", version: 3, recorded: true, rule_engine: "On" });
      }
      return answered(input, init);
    }));
    render(<Waf round={12} side="defence" placement="main" />);

    fireEvent.input(await screen.findByLabelText("crs-setup.conf"), { target: { value: "deny 203.0.113.7;\n" } });
    fireEvent.click(screen.getByRole("button", { name: t("rules.test") }));
    await waitFor(() => expect((screen.getByText(t("rules.apply")).closest("button") as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(screen.getByText(t("rules.apply")));

    await waitFor(() => expect(screen.getByText(t("rules.apply")).closest("button")?.getAttribute("aria-busy")).not.toBe("true"));
    expect((screen.getByLabelText("crs-setup.conf") as HTMLTextAreaElement).value).toBe("deny 203.0.113.7;\n");
    expect((screen.getByLabelText("crs-setup.conf") as HTMLTextAreaElement).readOnly).toBe(true);
    expect(document.body.textContent).not.toContain(t("common.loading"));
    expect(document.body.textContent).not.toContain(["Sec", "Rule", "Engine On으로"].join(""));
    expect([...document.querySelectorAll("option")].map((option) => option.textContent).filter((label) => label?.endsWith(" *"))).toEqual([]);

    landFresh();
    await waitFor(() => expect((screen.getByLabelText("crs-setup.conf") as HTMLTextAreaElement).readOnly).toBe(false));
    expect(document.body.textContent).not.toContain(["Sec", "Rule", "Engine On"].join(""));
  });

  it("does not tell the learner to switch the mode in an ended round", async () => {
    wafAnswering(true);
    const answered = vi.mocked(fetch).getMockImplementation()!;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input).endsWith("/defence/state/") || roundDetailUrl(String(input))) {
        return new Response(JSON.stringify({ phase: "ended" }), { status: 200, headers: { "Content-Type": "application/json" } });
      }
      return answered(input, init);
    }));
    render(<Waf round={13} side="defence" placement="main" />);

    await screen.findByLabelText("crs-setup.conf");
    await waitFor(() => expect(screen.queryByRole("button", { name: t("rules.test") })).toBeNull());
    expect(screen.queryByRole("button", { name: t("rules.apply") })).toBeNull();
    expect(document.body.textContent).not.toContain("끝난 라운드라");
    expect(document.body.textContent).not.toContain("차단하지 않았");
    expect(document.body.textContent).not.toContain("번 버전을 적용했습니다");
    expect(document.body.textContent).not.toContain(["Sec", "Rule", "Engine On으로"].join(""));
  });

  it("keeps the test button ready while it re-reads a WAF changed from the terminal", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    wafAnswering(false);
    render(<Waf round={15} side="defence" placement="main" />);
    fireEvent.input(await screen.findByLabelText("crs-setup.conf"), { target: { value: "deny 203.0.113.9;\n" } });
    await waitFor(() => expect((screen.getByRole("button", { name: t("rules.test") }) as HTMLButtonElement).disabled).toBe(false));
    const answered = vi.mocked(fetch).getMockImplementation()!;
    let rereads = 0;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input).endsWith("/defence/waf/")) {
        rereads += 1;
        return new Promise<Response>(() => undefined);
      }
      return answered(input, init);
    }));
    await vi.waitFor(() => expect(vi.getTimerCount()).toBe(1));
    await vi.advanceTimersByTimeAsync(UNRECORDED_REREAD_MS);
    await vi.waitFor(() => expect(rereads).toBe(1));
    expect(screen.queryByRole("button", { name: "읽는 중" })).toBeNull();
    expect((screen.getByRole("button", { name: t("rules.test") }) as HTMLButtonElement).disabled).toBe(false);
    vi.useRealTimers();
  });

  it("lists the applied version as soon as the apply answers, before the versions are read again", async () => {
    document.cookie = "cr_csrf=token";
    localStorage.clear();
    wafAnswering(true);
    const answered = vi.mocked(fetch).getMockImplementation()!;
    let applied = false;
    const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (/\/api\/rounds\/\d+\/$/.test(url)) return new Response(JSON.stringify({ phase: "running" }), { status: 200, headers: { "Content-Type": "application/json" } });
      if (init?.method === "POST" && url.endsWith("/waf/test/")) {
        return json({ test: 6, ok: true, passed: true, failed_benign: [], untested_benign: [], errors: [], cases: [], untested: [], against_applied: [] });
      }
      if (init?.method === "POST" && url.endsWith("/waf/apply/")) {
        applied = true;
        return json({ version: 3, applied_at: "2026-11-21T10:05:00Z", same_as_tested: true, sha: "c0ffee00c0ffee00aa" });
      }
      if (url.endsWith("/ids/rules/versions/")) return json([]);
      if (applied && (url.endsWith("/waf/versions/") || url.endsWith("/defence/waf/"))) return new Promise<Response>(() => undefined);
      return answered(input, init);
    }));
    render(<><Waf round={16} side="defence" placement="main" /><RuleVersions round={16} side="defence" placement="aside" /></>);
    const third = t("versions.line", { engine: tFor("engine", "waf"), version: 3 });

    fireEvent.input(await screen.findByLabelText("crs-setup.conf"), { target: { value: "deny 203.0.113.7;\n" } });
    fireEvent.click(screen.getByRole("button", { name: t("rules.test") }));
    await waitFor(() => expect((screen.getByText(t("rules.apply")).closest("button") as HTMLButtonElement).disabled).toBe(false));
    expect(screen.queryByText(third)).toBeNull();
    fireEvent.click(screen.getByText(t("rules.apply")));

    expect(await screen.findByText(third)).toBeTruthy();
  });

  it("asks for no applied version before the round's first one exists (review r47 C4)", async () => {
    const asked: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      asked.push(url);
      const reply = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
      if (/\/api\/rounds\/\d+\/$/.test(url)) return reply({ phase: "created" });
      if (url.includes("/events/")) return reply({ events: [], next: 0 });
      if (url.endsWith("/waf/versions/")) return reply([]);
      return reply({ files: [{ path: SETUP, text: "deny all;\n" }], sha: "9be1c04f7a3d2e58aa", version: 0, recorded: false });
    }));
    render(<Waf round={8} side="defence" placement="main" />);
    await screen.findByLabelText("crs-setup.conf");
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(asked.filter((url) => /\/waf\/versions\/\d+\/$/.test(url))).toEqual([]);
  });

  it("says when the files on the WAF are not the recorded version", async () => {
    wafAnswering(false);
    render(<Waf round={7} side="defence" placement="main" />);

    expect(await screen.findByText(t("waf.not_running"))).toBeTruthy();
  });
});

describe("rule test for the learner", () => {
  const row = (name: string, malicious: boolean, sent: boolean, refused: boolean) => ({ case: name, title: `title ${name}`, malicious, alerted: refused, refused, corroborated: null, recorded_run: false, kind: malicious ? (sent ? "attack" : "probe") : "benign", sent, alerts: [] });
  const result = {
    test: 41, ok: true, passed: true, failed_benign: [], untested_benign: [], denied_customers: [], errors: [], untested: [{ case: "board-sqli-orderby-sqlmap", reason: "tool_case" }],
    against_applied: [{ case: "board-xss", was: false, now: true }],
    cases: [row("board-sqli-search", true, true, true), row("board-xss", true, false, true), row("board-path", true, false, false), row("board-normal-search", false, false, false)],
    attacker_requests: { replayed: 0, refused: 0, tool_runs: 2 },
    attack_cases: { count: 1, refused: 1, alerted: 1 }, probe_cases: { count: 2, refused: 1, alerted: 1 },
    summary: summaryOf([1, 1, 1, 0], [2, 1, 1, 0], [1, 0, 0, 0], [0, 0, 0, 0]),
    untested_tools: [{ tool: "sqlmap", runs: 2 }],
  };

  it("counts the attacker's own attacks apart from probes, lists each probe the count names, and names untested work by tool", () => {
    render(<RuleTestSection engine="waf" stale={false} result={result as never} />);
    expect(outcomeLine("case_kind.attack")).toContain(`${t("rule_test.refused")}1`);
    expect(outcomeLine("r25.case_kind.probe")).toContain(`${t("r25.case_kind.probe")}${t("r30.rule_test.count.denied_value", { count: "2" })}`);
    expect(outcomeLine("r25.case_kind.probe")).toContain(`${t("rule_test.missed")}1`);
    expect(document.body.textContent).toContain("title board-sqli-search");
    expect(document.body.textContent).toContain("title board-xss");
    expect(document.body.textContent).toContain("title board-path");
    expect(document.body.textContent).not.toContain("board-sqli-orderby-sqlmap");
    expect(screen.getByText(t("r26.rule_test.tool_runs", { tool: "sqlmap", runs: "2" }))).toBeTruthy();
  });
});

describe("RuleTestTable", () => {
  it("names an attack row the attacker sent as an attack and one replayed only from probes as probes", () => {
    render(<RuleTestTable cases={[
      { case: "board-sqli-search", malicious: true, alerted: true, refused: true, corroborated: true, recorded_run: false, kind: "attack" as const, sent: true, denied: false, alerts: [] },
      { case: "board-xss", malicious: true, alerted: true, refused: true, corroborated: true, recorded_run: false, kind: "probe" as const, sent: false, denied: false, alerts: [] },
    ]} />);
    const heads = [...document.querySelectorAll("td[colspan]")].map((cell) => cell.textContent);
    expect(heads).toEqual([t("case_kind.attack"), t("r25.case_kind.probe")]);
    expect(linesByKind([{ case: "x", malicious: false, alerted: false, refused: false, corroborated: null, recorded_run: false, kind: "benign" as const, sent: false, denied: false, alerts: [] }]))
      .toEqual([{ head: "benign" }, expect.objectContaining({ case: "x" })]);
  });

  it("shows an attack the test did not stop in plain words, with no badge", () => {
    render(<RuleTestTable cases={[{ case: "corp-role", malicious: true, alerted: false, refused: false, corroborated: null, recorded_run: false, kind: "probe" as const, sent: false, denied: false, alerts: [] }]} />);
    expect(screen.getByText(t("rule_test.missed")).className).toBe("");
    expect(document.querySelector(".badge")).toBeNull();
  });

  it("puts no tag on a replayed tool case and no grey line under the table", () => {
    render(<RuleTestTable cases={[{ case: "board-sqli-orderby-sqlmap", malicious: true, alerted: true, refused: null, corroborated: true, recorded_run: true, kind: "tool" as const, sent: false, denied: false, alerts: [{ rule: "2006445", signature: "ET WEB_SERVER SQL Injection" }] }]} />);
    expect(screen.getByText(t("rule_test.alerted")).className).toBe("tone-ok");
    expect(document.querySelector(".badge")).toBeNull();
    expect(document.body.textContent).not.toContain("pcap");
  });

  it("opens a refused row to the request the WAF refused, as it was recorded", () => {
    render(<RuleTestTable cases={[{ case: "board-normal-search-with-apostrophe", malicious: false, alerted: true, refused: true, corroborated: null, recorded_run: false, kind: "benign" as const, sent: false, denied: false, alerts: [], request: { method: "GET", host: "board.com", path: "/search/?q=O%27Reilly", body: null } }]} />);
    expect(screen.getByText(t("rule_test.refused_request"))).toBeTruthy();
    expect(document.body.textContent).toContain("GET /search/?q=O%27Reilly");
    expect(document.body.textContent).toContain("Host: board.com");
  });

  it("folds repeated alerts of one rule into one line with a count", () => {
    const alert = { rule: "942100", signature: "SQL Injection Attack Detected via libinjection" };
    render(<RuleTestTable cases={[{ case: "board-sqli-search", malicious: true, alerted: true, refused: true, corroborated: true, recorded_run: false, kind: "probe" as const, sent: false, denied: false, alerts: [alert, alert, alert, { rule: "949110", signature: "Inbound Anomaly Score Exceeded" }] }]} />);
    expect(screen.getAllByText("942100").length).toBe(1);
    expect(screen.getByText(t("r53.rule_test.rule_matches", { count: "3" }).replace(/\u00a0/g, " "))).toBeTruthy();
    expect(screen.getByText("949110")).toBeTruthy();
  });

  it("says what the signature must contain when it does not match the case", () => {
    render(<RuleTestTable cases={[{ case: "corp-role", malicious: true, alerted: true, refused: false, corroborated: false, expect: "[administrator]", recorded_run: false, kind: "probe" as const, sent: false, denied: false, alerts: [{ rule: "10001", signature: "wp_capabilities injection" }] }]} />);
    expect(screen.getByText(t("corroborated.expect", { expect: "[administrator]" }))).toBeTruthy();
  });

  it("hides the signature match and alert columns when no row drew an alert", () => {
    const quiet = [{ case: "board-normal-search", malicious: false, alerted: false, refused: false, corroborated: null, recorded_run: false, kind: "benign" as const, sent: false, denied: false, alerts: [] }];
    expect(caseColumns(quiet).map((column) => column.key)).toEqual(["case", "result"]);
    const loud = [...quiet, { case: "board-sqli-search", malicious: true, alerted: true, refused: true, corroborated: true, recorded_run: false, kind: "probe" as const, sent: false, denied: false, alerts: [{ rule: "942100", signature: "SQL Injection" }] }];
    expect(caseColumns(loud).map((column) => column.key)).toEqual(["case", "result", "corroborated", "alerts"]);
  });

  it("leaves the signature match blank for a row that drew no alert, whatever the API says", () => {
    render(<RuleTestTable cases={[
      { case: "board-sqli-orderby", malicious: true, alerted: false, refused: null, corroborated: false, recorded_run: false, kind: "probe" as const, sent: false, denied: false, alerts: [] },
      { case: "board-normal-search", malicious: false, alerted: false, refused: null, corroborated: null, recorded_run: false, kind: "benign" as const, sent: false, denied: false, alerts: [] },
    ]} />);
    expect(screen.queryByText(t("corroborated.no"))).toBeNull();
    expect(screen.queryByText(t("corroborated.yes"))).toBeNull();
  });

  it("says per case whether the WAF refused it and whether the IDS alerted on it", () => {
    render(<RuleTestTable cases={[
      { case: "board-sqli-search", malicious: true, alerted: true, refused: true, corroborated: true, recorded_run: false, kind: "probe" as const, sent: false, denied: false, alerts: [] },
      { case: "board-normal-search", malicious: false, alerted: false, refused: false, corroborated: null, recorded_run: false, kind: "benign" as const, sent: false, denied: false, alerts: [] },
      { case: "board-xss", malicious: true, alerted: true, refused: null, corroborated: true, recorded_run: false, kind: "probe" as const, sent: false, denied: false, alerts: [] },
      { case: "board-normal-sort", malicious: false, alerted: false, refused: null, corroborated: null, recorded_run: false, kind: "benign" as const, sent: false, denied: false, alerts: [] },
    ]} />);
    expect(screen.getByText(t("rule_test.refused"))).toBeTruthy();
    expect(screen.getByText(t("rule_test.let_through"))).toBeTruthy();
    expect(screen.getByText(t("rule_test.alerted"))).toBeTruthy();
    expect(screen.getByText(t("rule_test.no_alert"))).toBeTruthy();
    expect(document.body.textContent).not.toMatch(/정탐|미탐|오탐|정상 통과/);
  });
});

describe("time limit", () => {
  const ends = "2026-12-03T05:40:00Z";
  const at = (seconds: number) => Date.parse(ends) - seconds * 1000;

  it("counts the time left down to the second and warns only in the last minute", () => {
    expect(timeLeft(ends, at(754.2))).toBe("12:35");
    expect(timeLeft(ends, at(0))).toBe("00:00");
    expect(timeLeft(ends, at(-5))).toBe("00:00");
    expect(inLastMinute(ends, at(61))).toBe(false);
    expect(inLastMinute(ends, at(60))).toBe(true);
    expect(inLastMinute(ends, at(0))).toBe(false);
    expect(inLastMinute(null, at(30))).toBe(false);
  });

  it("says why the loot box takes nothing", () => {
    const state = { phase: "running", ends_at: ends, end_reason: null, remaining: { left: 2, total: 5 } };
    expect(lootClosedText(state as never, at(30))).toBeNull();
    expect(lootClosedText(state as never, at(-1))).toBe(t("loot.closed.time_up"));
    expect(lootClosedText({ ...state, remaining: { left: 0, total: 5 } } as never, at(30))).toBe(t("loot.closed.origins_spent"));
    expect(lootClosedText({ ...state, phase: "ended", end_reason: "time_limit" } as never, at(-1))).toBeNull();
    expect(lootClosedText({ ...state, phase: "created" } as never, at(30))).toBe(t("loot.closed.not_started"));
  });
});

describe("rule panes of an ended round", () => {
  const rules = "alert http any any -> any any (msg:\"sqli\"; sid:1000001;)\n";

  function endedAnswering(rulesBody: unknown, test: unknown) {
    localStorage.clear();
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      const reply = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
      if (url.includes("/events/")) return reply({ events: [], next: 0 });
      if (url.endsWith("/defence/state/") || roundDetailUrl(url)) return reply({ phase: "ended" });
      if (url.endsWith("/versions/")) return reply([]);
      if (url.includes("/tests/")) return reply(test);
      return reply(rulesBody);
    }));
  }

  it("says only that the round ended, with no step to take, on the IDS pane", async () => {
    endedAnswering({ text: rules, version: 1, recorded: false, tested: 9 },
      { test: 9, ok: true, passed: true, failed_benign: [], untested_benign: [], errors: [], cases: [], untested: [], against_applied: [] });
    render(<IdsRules round={81} side="defence" placement="main" />);
    expect(await screen.findByText(t("rule_test.passed.ended.ids"))).toBeTruthy();
    expect(screen.queryByRole("button", { name: t("rules.test") })).toBeNull();
    const text = document.body.textContent ?? "";
    expect(text).not.toContain(t("ids.not_running"));
  });

  it("says only that the round ended, with no step to take, on the WAF pane", async () => {
    endedAnswering({ files: [{ path: "/etc/waf/crs-setup.conf", text: "deny all;\n" }], sha: "9be1c04f7a3d2e58aa", version: 2, recorded: false, rule_engine: "On" }, {});
    render(<Waf round={82} side="defence" placement="main" />);
    const editor = await screen.findByLabelText("crs-setup.conf");
    fireEvent.input(editor, { target: { value: "deny 203.0.113.9;\n" } });
    const text = document.body.textContent ?? "";
    for (const key of ["waf.not_running", "rules.apply_needs_test"] as const) {
      expect(text).not.toContain(t(key));
    }
  });
});

describe("rule test counters", () => {
  const replayed = [
    { case: "board-sqli-search", malicious: true, alerted: false, refused: null, corroborated: null, recorded_run: false, kind: "probe" as const, sent: false, denied: false, alerts: [] },
    { case: "board-normal-search", malicious: false, alerted: false, refused: null, corroborated: null, recorded_run: false, kind: "benign" as const, sent: false, denied: false, alerts: [] },
  ];

  it("shows no counters when the engine refused the rules", () => {
    render(<RuleTestSection engine="ids" stale={false} result={{ test: 5, ok: false, passed: false, failed_benign: [], untested_benign: [], errors: [], cases: replayed, untested: [], against_applied: [] } as never} />);
    expect(screen.getByText(t("rule_test.failed_engine"))).toBeTruthy();
    expect(document.body.textContent).not.toContain(t("rule_test.count.attack_alerted"));
    expect(document.body.textContent).not.toContain(t("rule_test.count.benign_alerted"));
  });

  it("names the cases it counts in full, attack cases and benign cases", () => {
    render(<RuleTestSection engine="ids" stale={false} result={{ test: 6, ok: true, passed: true, failed_benign: [], untested_benign: [], errors: [], cases: replayed, untested: [], against_applied: [], summary: summaryOf([0, 0, 0, 0], [1, 0, 0, 0], [1, 0, 0, 0], [0, 0, 0, 0]) } as never} />);
    expect(screen.getByText(t("r26.rule_test.count.probe_alerted"))).toBeTruthy();
    expect(screen.queryByText(t("rule_test.count.attack_alerted"))).toBeNull();
    expect(t("rule_test.count.attack_alerted")).toMatch(/공격$/);
    expect(t("rule_test.count.benign_alerted")).toMatch(/정상 요청$/);
  });
});

describe("WAF test of the attacker's own requests", () => {
  it("says how many of the attacker's requests the rules refused and how many passed, from the summary the platform sends", () => {
    render(<RuleTestSection engine="waf" stale={false} result={{ test: 727, ok: true, passed: true, failed_benign: [], untested_benign: [], denied_customers: [], errors: [], cases: [], untested: [], against_applied: [], attacker_requests: { replayed: 738, refused: 720 }, summary: summaryOf([0, 0, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0], [738, 720, 0, 18]) } as never} />);
    expect(outcomeLine("r40.rule_test.section.attacker")).toEqual([
      `${t("r40.rule_test.section.attacker")}${t("r30.rule_test.count.denied_value", { count: "738" })}`, `${t("rule_test.refused")}720`,
      `${t("r30.rule_test.deny")}0`, `${t("rule_test.missed")}18`]);
  });

  it("says nothing about the attacker's requests when the attacker has sent none", () => {
    render(<RuleTestSection engine="waf" stale={false} result={{ test: 728, ok: true, passed: true, failed_benign: [], untested_benign: [], denied_customers: [], errors: [], cases: [], untested: [], against_applied: [], attacker_requests: { replayed: 0, refused: 0 } } as never} />);
    expect(screen.queryByText(t("r40.rule_test.section.attacker"))).toBeNull();
  });

  it("shows nothing about the attacker's requests on an IDS test", () => {
    render(<RuleTestSection engine="ids" stale={false} result={{ test: 729, ok: true, passed: true, failed_benign: [], untested_benign: [], errors: [], cases: [], untested: [], against_applied: [], attacker_requests: { replayed: 0, refused: 0 } } as never} />);
    expect(screen.queryByText(t("r40.rule_test.section.attacker"))).toBeNull();
  });
});

describe("IdsRules", () => {
  it("asks for no reload, and repeats no test result, while the sensor's changed file has not passed a test (review r47 C2)", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      const reply = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
      if (/\/api\/rounds\/\d+\/$/.test(url)) return reply({ phase: "running" });
      if (url.includes("/events/")) return reply({ events: [], next: 0 });
      if (url.endsWith("/versions/")) return reply([]);
      if (url.endsWith("/defence/state/")) return reply({ phase: "running" });
      return reply({ text: "alert http any any -> any any (sid:7;)\n", path: "/etc/suricata/rules/local.rules", version: 1, recorded: false, tested: null });
    }));
    render(<IdsRules round={63} side="defence" placement="main" />);
    await screen.findByText("/etc/suricata/rules/local.rules");
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(document.body.textContent).not.toContain(t("ids.not_running"));
    expect(document.querySelector(".notice-info")).toBeNull();
  });

  it("puts each Suricata error line of a refused rule on its own line", () => {
    render(<RuleProblems problems={[
      { path: "text", code: "suricata_syntax", line: 15, message: "E: detect: error parsing signature" },
      { path: "text", code: "suricata_syntax", message: "E: suricata: Loading signatures failed." },
    ]} />);
    const first = screen.getByText(/E: detect: error parsing signature/);
    const second = screen.getByText("E: suricata: Loading signatures failed.");
    expect(first.closest(".stack-sm")).toBe(second.closest(".stack-sm"));
    expect(first.closest(".mono")).not.toBe(second.closest(".mono"));
  });

  it("says a failed WAF test in one line with the counts and the mistake, leaving the request names to the table (review r45 C7)", () => {
    const benign = { case: "board-normal-search", title: "작은따옴표가 들어간 일반 검색", malicious: false, kind: "benign", outcome: "refused", alerts: [] };
    render(<RuleTestSection engine="waf" stale={false} result={{ test: 627, ok: true, passed: false, failed_benign: ["board-normal-search"], untested_benign: [], denied_customers: ["175.192.0.11"], errors: [], cases: [benign], untested: [], against_applied: [], mistake: { kinds: ["benign_refused", "customer_denied"], counted: true, left: 1 } } as never} />);
    const line = [t("rule_test.failed_benign.waf", { count: 1 }), t("rule_test.denied_customers", { addresses: "175.192.0.11" }), t("rule_test.mistake.counted", { count: 2 })].join(t("rule_test.failed.and"));
    const notice = screen.getByText(line);
    expect(notice.textContent).not.toContain("작은따옴표");
    expect(document.body.textContent).toContain("작은따옴표가 들어간 일반 검색");
  });

  it("names how many benign requests one counted mistake refused and lists each request on its own row", () => {
    const [made] = mistakeLines([{ kinds: ["benign_refused", "customer_denied"], engine: "waf", test: 627, at: "2026-12-01T15:47:00Z",
      cases: [{ case: "board-normal-search", title: "작은따옴표가 들어간 일반 검색" }, { case: "board-normal-list", title: "글 목록" }], addresses: ["175.192.0.11"] }]);
    expect(made?.line).toContain(t("mistakes.benign_refused.waf", { count: 2 }));
    expect(made?.line).toContain("175.192.0.11");
    expect(made?.requests).toEqual(["작은따옴표가 들어간 일반 검색", "글 목록"]);
  });

  it("words a failed IDS test as alerting on a benign case, not blocking it", () => {
    render(<RuleTestSection engine="ids" stale={false} result={{ test: 4, ok: true, passed: false, failed_benign: ["board-normal-search"], untested_benign: [], denied_customers: [], errors: [], cases: [], untested: [], against_applied: [] } as never} />);
    const said = document.body.textContent ?? "";
    expect(said).toContain("알림");
    expect(said).not.toMatch(/막았|차단/);
  });

  it("shows the last test of the rules on the sensor in a browser that never ran it", async () => {
    const rules = "alert http any any -> any any (msg:\"sqli\"; sid:1000001;)\n";
    localStorage.clear();
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      const reply = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
      if (url.includes("/events/")) return reply({ events: [], next: 0 });
      if (url.endsWith("/versions/")) return reply([]);
      if (url.endsWith("/tests/9/")) return reply({ test: 9, ok: true, passed: true, failed_benign: [], untested_benign: [], errors: [], cases: [], untested: [], against_applied: [] });
      return reply({ text: rules, version: 1, recorded: true, tested: 9 });
    }));
    render(<IdsRules round={51} side="defence" placement="main" />);

    expect(await screen.findByText(t("rule_test.title"))).toBeTruthy();
    expect(screen.getByText(t("rule_test.passed.ids"))).toBeTruthy();
  });

  it("shows a test still replaying as running and reads it again until it has finished", async () => {
    const rules = "alert http any any -> any any (msg:\"sqli\"; sid:1000001;)\n";
    localStorage.clear();
    let reads = 0;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      const reply = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
      if (url.includes("/events/")) return reply({ events: [], next: 0 });
      if (url.endsWith("/versions/")) return reply([]);
      if (url.endsWith("/tests/12/")) {
        reads += 1;
        const running = reads === 1;
        return reply({ test: 12, running, ok: !running, passed: !running, failed_benign: [], untested_benign: [], denied_customers: [], mistake: null, errors: [], cases: [], untested: [], against_applied: [] });
      }
      return reply({ text: rules, version: 1, recorded: true, tested: 12 });
    }));
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      render(<IdsRules round={54} side="defence" placement="main" />);
      expect(await screen.findByText((text) => text === t("r20.rules.testing_elapsed", { seconds: Number(/\d+/.exec(text)?.[0] ?? -1) }))).toBeTruthy();
      expect(screen.queryByText(t("rule_test.title"))).toBeNull();
      await vi.advanceTimersByTimeAsync(RUNNING_TEST_READ_EVERY_MS);
      expect(await screen.findByText(t("rule_test.title"))).toBeTruthy();
    } finally {
      vi.useRealTimers();
    }
  });

  it("reads the sensor's rules again before a test and tests what the terminal wrote, with no sentence about it (review r55 S3)", async () => {
    let sensor = "alert http any any -> any any (msg:\"one\"; sid:1000001;)\n";
    const tested: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (/\/api\/rounds\/\d+\/$/.test(url)) return new Response(JSON.stringify({ phase: "running" }), { status: 200, headers: { "Content-Type": "application/json" } });
      const reply = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
      if (url.includes("/events/")) return reply({ events: [], next: 0 });
      if (url.endsWith("/versions/")) return reply([]);
      if (url.endsWith("/rules/test/")) {
        tested.push(JSON.parse(String(init?.body)).text);
        return reply({ test: 3, ok: true, passed: true, failed_benign: [], untested_benign: [], errors: [], cases: [], untested: [], against_applied: [] });
      }
      return reply({ text: sensor, version: 1, recorded: true });
    }));
    render(<IdsRules round={52} side="defence" placement="main" />);
    await screen.findByText(/sid:1000001/);
    sensor = "alert http any any -> any any (msg:\"two\"; sid:9000005;)\n";
    fireEvent.click(screen.getByRole("button", { name: t("rules.test") }));
    await waitFor(() => expect(tested).toEqual([sensor]));
    expect(await screen.findByText(/sid:9000005/)).toBeTruthy();
    expect(screen.queryByText(/sid:1000001/)).toBeNull();
    expect(document.querySelector(".notice-info")).toBeNull();
  });

  it("shows the test counter as soon as the test is pressed, while the sensor's rules are still being read again (review r49 F2)", async () => {
    const rules = "alert http any any -> any any (msg:\"one\"; sid:1000001;)\n";
    let rulesReads = 0;
    let releaseReread: () => void = () => undefined;
    const rereadHeld = new Promise<void>((resolve) => { releaseReread = resolve; });
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      const reply = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
      if (/\/api\/rounds\/\d+\/$/.test(url)) return reply({ phase: "running" });
      if (url.includes("/events/")) return reply({ events: [], next: 0 });
      if (url.endsWith("/versions/")) return reply([]);
      if (url.endsWith("/rules/test/")) return reply({ test: 4, ok: true, passed: true, failed_benign: [], untested_benign: [], errors: [], cases: [], untested: [], against_applied: [] });
      if (url.endsWith("/ids/rules/")) {
        rulesReads += 1;
        if (rulesReads > 1) await rereadHeld;
      }
      return reply({ text: rules, version: 1, recorded: true });
    }));
    render(<IdsRules round={57} side="defence" placement="main" />);
    await screen.findByText(/sid:1000001/);
    await waitFor(() => expect((screen.getByRole("button", { name: t("rules.test") }) as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(screen.getByRole("button", { name: t("rules.test") }));
    expect(await screen.findByText(t("r20.rules.testing_elapsed", { seconds: 0 }))).toBeTruthy();
    expect(rulesReads).toBe(2);
    releaseReread();
    expect(await screen.findByText(t("rule_test.title"))).toBeTruthy();
  });

  it("turns the test button off once the round has ended instead of waiting for a 409", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      const reply = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
      if (url.includes("/events/")) return reply({ events: [], next: 0 });
      if (url.endsWith("/versions/")) return reply([]);
      if (url.endsWith("/defence/state/") || roundDetailUrl(url)) return reply({ phase: "ended" });
      return reply({ text: "alert http any any -> any any (msg:\"one\"; sid:1000001;)\n", version: 1, recorded: true });
    }));
    render(<IdsRules round={53} side="defence" placement="main" />);
    await waitFor(() => expect(screen.queryByRole("button", { name: t("rules.test") })).toBeNull());
  });
});

describe("rule versions after an apply", () => {
  it("reloads the sidebar's 적용 기록 when the WAF pane applies, with no event needed", async () => {
    let applied = 1;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      const reply = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
      if (url.includes("/events/")) return reply({ events: [], next: 0 });
      if (url.endsWith("/waf/versions/")) {
        return reply(Array.from({ length: applied }, (_, index) => ({ version: index + 1, applied_at: `2026-11-21T10:0${index}:00Z`, tested: null, same_as_tested: false, sha: `sha${index + 1}`, source: "console" })));
      }
      return reply([]);
    }));
    render(<RuleVersions round={61} side="defence" placement="main" />);
    await screen.findByText("sha1");
    applied = 2;
    reloadRuleVersions(61, "waf");
    expect(await screen.findByText("sha2")).toBeTruthy();
  });
});

describe("rule versions while the round is preparing", () => {
  it("shows the starting rules with no time until the server settles the round's start, then the one time it sends (review r39 2.4)", async () => {
    let settled = false;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      const reply = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
      if (url.includes("/events/")) return reply({ events: [], next: 0 });
      if (url.endsWith("/waf/versions/")) return reply([{ version: 1, applied_at: settled ? "2026-11-21T07:46:00Z" : null, tested: null, same_as_tested: false, sha: "sha1", source: "setup" }]);
      return reply([]);
    }));
    render(<RuleVersions round={62} side="defence" placement="aside" />);
    await screen.findByText(t("versions.line", { engine: tFor("engine", "waf"), version: 1 }));
    expect(document.querySelector(".row-line-time")?.textContent).toBe("");
    settled = true;
    reloadRuleVersions(62, "waf");
    await waitFor(() => expect(document.querySelector(".row-line-time")?.textContent).toBe(clock("2026-11-21T07:46:00Z")));
  });
});

describe("re-reading rules changed from the terminal", () => {
  it("does not re-read while a rule test runs", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    const reread = vi.fn();
    function Reader({ paused }: { paused: boolean }) {
      useRereadUntilRecorded(70, "waf", false, false, reread, paused);
      return null;
    }
    const shown = render(<Reader paused />);
    await vi.advanceTimersByTimeAsync(UNRECORDED_REREAD_MS * 3);
    expect(reread).not.toHaveBeenCalled();
    shown.rerender(<Reader paused={false} />);
    await vi.advanceTimersByTimeAsync(UNRECORDED_REREAD_MS);
    expect(reread).toHaveBeenCalledTimes(1);
    vi.useRealTimers();
  });
});

describe("IdsRules after a terminal reload", () => {
  it("reads the sensor's rules again while they differ from the last applied version, until it is recorded", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    let recorded = false;
    let reads = 0;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (/\/api\/rounds\/\d+\/$/.test(url)) return new Response(JSON.stringify({ phase: "running" }), { status: 200, headers: { "Content-Type": "application/json" } });
      const reply = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
      if (url.includes("/events/")) return reply({ events: [], next: 0 });
      if (url.endsWith("/versions/")) return reply([]);
      if (url.endsWith("/defence/state/")) return reply({ phase: "running" });
      reads += 1;
      return reply({ text: "alert http any any -> any any (msg:\"one\"; sid:1000001;)\n", version: 1, recorded });
    }));
    render(<IdsRules round={62} side="defence" placement="main" />);
    await vi.waitFor(() => expect(vi.getTimerCount()).toBe(1));
    recorded = true;
    const before = reads;
    await vi.advanceTimersByTimeAsync(UNRECORDED_REREAD_MS);
    await vi.waitFor(() => expect(vi.getTimerCount()).toBe(0));
    expect(reads).toBeGreaterThan(before);
    const after = reads;
    await vi.advanceTimersByTimeAsync(UNRECORDED_REREAD_MS * 2);
    expect(reads).toBe(after);
    vi.useRealTimers();
  });
});

describe("RoundHeader past the time limit", () => {
  it("shows a running round whose limit has passed as ending rather than running", () => {
    const endsAt = "2026-11-21T10:00:00Z";
    expect(shownPhase({ phase: "running", ending: false, ends_at: endsAt }, Date.parse(endsAt) - 1)).toBe("running");
    expect(shownPhase({ phase: "running", ending: false, ends_at: endsAt }, Date.parse(endsAt) + 1)).toBe("ending");
    expect(shownPhase({ phase: "ended", ending: false, ends_at: endsAt }, Date.parse(endsAt) + 1)).toBe("ended");
    expect(shownPhase({ phase: "running", ending: true, ends_at: null }, 0)).toBe("ending");
    expect(shownPhase({ phase: "ended", ending: true, ends_at: endsAt }, Date.parse(endsAt) + 1)).toBe("ended");
  });
});

describe("RoundHeader opponent", () => {
  it("names only the other side's player, with no run state beside the bot", () => {
    const players = [
      { side: "attack", client: "bot", username: null, bot_name: "claude-code", step: "2", bot_run: "failed", left_of_round_s: null },
      { side: "defence", client: "human", username: "learner-one", bot_name: "", step: "", bot_run: null, left_of_round_s: null },
    ] as Parameters<typeof opponentFacts>[0];
    expect(opponentFacts(players, "defence").map((fact) => fact.value)).toEqual([t("round.player_bot", { name: tFor("bot_step", "2") })]);
    expect(opponentFacts(players, "attack").map((fact) => [fact.label, fact.value])).toEqual([[t("round.opponent"), "learner-one"]]);
  });
});

describe("staff objective label", () => {
  it("names a chosen objective in Korean beside its key, and by its key when the wargame does not name it", () => {
    const names = objectiveNamesOf({ id: "board", objectives: [{ key: "board-auth-user-admin", name: "Board admin account" }] } as unknown as Parameters<typeof objectiveNamesOf>[0]);
    expect(objectiveLabel(names, "board-auth-user-admin")).toBe("Board admin account · board-auth-user-admin");
    expect(objectiveLabel(names, "board-unknown")).toBe("board-unknown");
  });
});

describe("staff wargame label", () => {
  it("names the wargame by its Korean name alone (r34 B5)", () => {
    expect(wargameLabel("board")).toBe(t("wargame.board"));
  });
});

describe("applied version note", () => {
  const version = { version: 1, applied_at: "2026-11-20T09:00:00Z", tested: null, same_as_tested: false, sha: "abc", source: "setup" as const };

  it("calls the round-start version the starting rules and never says a live change went untested", () => {
    expect(versionNoteKey(version)).toBe("versions.starting_rules");
    expect(versionNoteKey({ ...version, version: 2, source: "terminal" })).toBeNull();
    expect(versionNoteKey({ ...version, version: 2, source: "terminal", tested: 5, same_as_tested: true })).toBeNull();
  });
});

describe("Site pane", () => {
  it("loads the target from the console's own /site/ path in a frame that runs no script", () => {
    render(<SiteFrame src={`${siteBase(12, "board.com")}/posts/1/`} title="site" frameRef={{ current: null }} onLoad={() => undefined} />);
    const frame = screen.getByTitle("site") as HTMLIFrameElement;

    expect(frame.getAttribute("src")).toBe("/site/12/board.com/posts/1/");
    expect(frame.getAttribute("sandbox")?.split(" ").sort()).toEqual(["allow-forms", "allow-same-origin"]);
  });

  it("says the site is opening over the frame until the frame has loaded", () => {
    const page = render(<SiteFrame src="/site/12/board.com/" title="site" frameRef={{ current: null }} onLoad={() => undefined} waiting={t("r54.site.opening_for", { seconds: 3 })} />);
    expect(screen.getByRole("status").textContent).toBe(t("r54.site.opening_for", { seconds: 3 }));
    page.rerender(<SiteFrame src="/site/12/board.com/" title="site" frameRef={{ current: null }} onLoad={() => undefined} />);
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("reads the address the frame went to from the frame itself", () => {
    const at = (pathname: string, search: string) => ({ contentWindow: { location: { pathname, search } } }) as unknown as HTMLIFrameElement;

    expect(framedPath(at("/site/12/board.com/posts/2/", "?page=3"))).toBe("/site/12/board.com/posts/2/?page=3");
    expect(framedPath(at("/login/", ""))).toBeNull();
    expect(framedPath(null)).toBeNull();
  });
});

describe("r26 console and result fixes", () => {
  const reply = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });

  it("puts at least one second in the response time cell when the deny was already in place before the first attack action", () => {
    const lost = [{ key: "a", name: "A", difficulty: 2, detected: true, responded: true, response_seconds: 1, attributed_marker: null, penalty: false,
      responded_by: { kind: "origin_spent" as const, at: "2026-01-01T03:04:00Z", ip: "5.188.10.10", by: "deny" as const, version: null } }];
    render(<ScoreReport score={{ ...score, pending: false, objectives: { lost, kept: [], weighted: 0 } }} />);
    expect(screen.getByText(t("result.seconds", { seconds: "1" }))).toBeTruthy();
  });

  it("makes every web address in a problem text a link that opens a new tab", () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => reply(String(input).includes("/events/") ? { events: [], next: 0 }
      : { phase: "running", matchup: "def_vs_bot", brief: { title: "P", summary: "", body: "- OWASP WSTG (https://owasp.org/www-project-web-security-testing-guide/)" } })));
    render(<Brief round={1} side="attack" placement="main" />);
    return waitFor(() => {
      const link = document.querySelector("a[href='https://owasp.org/www-project-web-security-testing-guide/']");
      expect(link?.getAttribute("target")).toBe("_blank");
    });
  });

  it("shows no current IP and leaves the IPs left empty before the round has given one (review r49 F10)", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => reply(String(input).includes("/events/") ? { events: [], next: 0 }
      : { phase: "created", origins: [], remaining: { left: 0, total: 0, origin: null } })));
    render(<Origins round={9} side="attack" placement="aside" />);
    await screen.findByText(t("origins.left"));
    expect(screen.queryByText(t("origins.current"))).toBeNull();
    expect(document.body.textContent).not.toMatch(/배정|0 \/ 0/);
  });

  it("shows no Kibana frame once the round has ended, with no sentence about it", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => reply(String(input).includes("/events/") ? { events: [], next: 0 } : { phase: "ended" })));
    render(<Kibana round={9} side="defence" placement="main" />);
    await waitFor(() => expect(document.querySelector("iframe")).toBeNull());
    expect(document.body.textContent).not.toContain("Kibana 접속");
  });

  it("says the round has not started in the Kibana pane while the opponent has not started it (r43 R6)", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => reply(String(input).includes("/events/") ? { events: [], next: 0 } : { phase: "created" })));
    render(<Kibana round={11} side="defence" placement="main" />);
    expect(await screen.findByText(t("r43.kibana.before_start"))).toBeTruthy();
  });

  it("counts down to the judge in the ended Kibana pane and drops the line once the judge time has come (r43 R7)", async () => {
    const judgeAt = new Date(Date.now() + 30_000).toISOString();
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => reply(String(input).includes("/events/") ? { events: [], next: 0 }
      : { phase: "ended", ended: new Date().toISOString(), judge_at: judgeAt })));
    const page = render(<Kibana round={12} side="defence" placement="main" />);
    const [before, after] = t("r32.score.judge_in", { seconds: 0 }).split("0");
    await waitFor(() => expect(page.container.querySelector(".frame-empty")?.textContent).toMatch(new RegExp(`^${before}\\d+${after}$`)));
    page.unmount();
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => reply(String(input).includes("/events/") ? { events: [], next: 0 }
      : { phase: "ended", ended: new Date().toISOString(), judge_at: new Date(Date.now() - 1_000).toISOString() })));
    const judged = render(<Kibana round={13} side="defence" placement="main" />);
    await waitFor(() => expect(document.querySelector(".frame-empty")).not.toBeNull());
    await new Promise((done) => setTimeout(done, 20));
    expect(judged.container.querySelector(".frame-empty")?.textContent).toBe("");
    expect(judged.container.textContent).toBe(t("pane.kibana"));
  });

  it("reads the round again at its time limit so the judge countdown starts there (review r45 C3)", async () => {
    const endsAt = new Date(Date.now() + 300).toISOString();
    const judgeAt = new Date(Date.now() + 30_300).toISOString();
    let reads = 0;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      if (String(input).includes("/events/")) return reply({ events: [], next: 0 });
      if (String(input).includes("/kibana/")) return reply({ space_url: "about:blank#kibana" });
      reads += 1;
      return reply(reads === 1 ? { phase: "running", ends_at: endsAt, judge_at: null } : { phase: "running", ends_at: endsAt, judge_at: judgeAt });
    }));
    const page = render(<Kibana round={14} side="defence" placement="main" />);
    const [before, after] = t("r32.score.judge_in", { seconds: 0 }).split("0");
    await waitFor(() => expect(page.container.querySelector(".frame-empty")?.textContent).toMatch(new RegExp(`^${before}\\d+${after}$`)), { timeout: 2000 });
    expect(reads).toBe(2);
  });

  it("asks for no Kibana space and no shell before the round runs", async () => {
    const asked: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      asked.push(String(input));
      return reply(String(input).includes("/events/") ? { events: [], next: 0 } : { phase: "created" });
    }));
    render(<><Kibana round={9} side="defence" placement="main" /><TerminalDefence round={9} side="defence" placement="main" /></>);
    await waitFor(() => expect(asked.some((url) => url.endsWith("/api/rounds/9/"))).toBe(true));
    await new Promise((done) => setTimeout(done, 20));
    expect(asked.filter((url) => url.includes("/kibana/") || url.includes("/terminal/"))).toEqual([]);
  });
});

describe("r31 one-line checks", () => {
  it("names the files a terminal change left apart from the applied version", () => {
    const live = [{ path: "/etc/nginx/defence/corp.com.conf", text: "deny 5.188.10.10;\n" }, { path: "/etc/nginx/http.conf", text: "" }];
    const applied = [{ path: "/etc/nginx/defence/corp.com.conf", text: "" }, { path: "/etc/nginx/http.conf", text: "" }];
    expect(changedFiles(live, applied)).toEqual(["corp.com.conf"]);
    expect(changedFiles(live, undefined)).toEqual([]);
  });

  it("shrinks every address label by the one scale the tightest needs", () => {
    expect(sharedScale([{ width: 100, free: 80 }, { width: 0, free: 10 }, { width: 50, free: 45 }])).toBe(0.8);
    expect(sharedScale([{ width: 0, free: 10 }])).toBe(1);
  });
});

describe("r32 rule test after a terminal change", () => {
  it("hides the old test table until a new test runs", () => {
    const result = { ok: true, passed: true, test: 1, cases: [{ case: "board-sqli-search", malicious: true, alerted: true, refused: true, corroborated: true, recorded_run: false, kind: "attack" as const, sent: true, denied: false, alerts: [] }], untested: [], failed_benign: [], untested_benign: [], against_applied: [], errors: [] } as never;
    const page = render(<RuleTestSection result={result} stale staleShownAbove engine="waf" />);
    expect(page.container.querySelector("table")).toBeNull();
    page.rerender(<RuleTestSection result={result} stale={false} staleShownAbove engine="waf" />);
    expect(page.container.querySelector("table")).not.toBeNull();
  });
});
