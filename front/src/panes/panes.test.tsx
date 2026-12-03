import { RoundHeader } from "../console/RoundHeader";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { score } from "../../mock/fixtures/result";
import { clock } from "../format";
import { AsideDock } from "../console/AsideDock";
import { t, tFor } from "../strings";
import { ConfirmButton, KeptPane } from "../ui";
import { inLastMinute, playerFacts, shownPhase, timeLeft } from "../console/RoundHeader";
import { FiredBadge } from "./AttackCases";
import { Brief } from "./Brief";
import { shellStateOf, TerminalDefence } from "./Terminal";
import { IdsRules, notRunningKey } from "./IdsRules";
import { mistakeText } from "./Mistakes";
import { fallenNames, lootClosedText } from "./Loot";
import { asMap, elementsOf, fitted, fittingScale, headingMiddle, nodeLabel, readableScale, stylesOf, zoneCaption, type Palette } from "./Map";
import { readFileSync } from "node:fs";
import { objectiveLossLabel, Objectives, objectivesChanged } from "./Objectives";
import { Kibana, presetKibana } from "./Kibana";
import { benignTitles, deniesAddress, rememberTest, RuleProblems, RuleTestSection, RuleTestTable, RUNNING_TEST_READ_EVERY_MS, Untested } from "./RuleBench";
import { reloadRuleVersions, RuleVersions, UNRECORDED_REREAD_MS, versionNoteKey } from "./RuleVersions";
import { missedText, reasonLines, respondedText, Score, SCORE_PENDING_READ_EVERY_MS, ScoreReport, spentText } from "./Score";
import { objectiveNamesOf, wargameLabel } from "./staff/catalog";
import { objectiveLabel } from "./staff/RoundSetupEditor";
import { Waf } from "./Waf";
import { Origins } from "./Origins";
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
    expect(parts).toEqual(["5.188.10.10", expect.stringMatching(/^ · \d\d:\d\d$/), " · deny"]);
    expect(document.body.textContent).not.toMatch(/deny나 limit_req|deny에 걸림|자세히/);
  });
});

describe("Brief", () => {
  it("names the target site's address on its own in the round bar, not in the origin card or the folded description", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      const body = url.includes("/events/") ? { events: [], next: 0 } : {
        round: 8, phase: "running", matchup: "def_vs_bot", objectives: [], takes_loot: true, origins: [], remaining: { left: 1, total: 2, origin: { ip: "5.188.10.10", label: "RU" } },
        brief: { title: "Problem", summary: "", body: "" }, target: { public_url: "http://board.com/", hosts: ["board.com"] }, players: [],
      };
      return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
    }));
    render(<><RoundHeader round={8} side="attack" target="http://board.com/" /><Origins round={8} side="attack" placement="aside-lead" /><Brief round={8} side="attack" placement="aside" /></>);
    expect(await screen.findByText(t("origins.current"))).toBeTruthy();
    expect(screen.getAllByText("http://board.com/").length).toBe(1);
    expect(screen.getByText("http://board.com/").closest(".aside, .aside-card, .card")).toBeNull();
  });
});

describe("IdsRules buttons", () => {
  it("gives every button on the tab a name, with versions and a test result shown", async () => {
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
    await screen.findByText(t("rule_test.numbered", { test: 3 }));
    await waitFor(() => expect(document.querySelectorAll("td button").length).toBe(3));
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
  it("shows each objective with its Korean state and the tally, on the defence side as the attacker's achievement", async () => {
    vi.stubGlobal("fetch", answering({ objectives }));
    render(docked(<Objectives round={41} side="defence" placement="aside-lead" />));
    await waitFor(() => expect(screen.getByText("Objective A")).toBeTruthy());
    expect(screen.getByText(t("objective.tally.defence", { lost: 1, total: 2 })).closest(".card-head")).not.toBeNull();
    expect(screen.getAllByText(t("objective.lost.defence")).length).toBe(1);
    expect(screen.getByText(t("objective.unseen"))).toBeTruthy();
    expect(document.body.textContent).not.toMatch(/\b(TP|FP|FN|TN)\b/);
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
    expect(screen.getAllByText(t("objective.lost.defence")).length).toBe(1);
    expect(screen.queryByText(t("objective.unseen"))).toBeNull();
    const tally = `${t("objective.tally.defence", { lost: 1, total: 3 })} · ${t("objective.tally.penalty", { count: 2 })}`;
    expect(screen.getByText(tally)).toBeTruthy();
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
    expect(screen.getAllByText(objectiveLossLabel({ state: "lost", penalty: true }, "attack")).length).toBe(score.objectives.lost.length);
  });

  it("reads 판정 대기 for a fallen objective's detection until the final judge", async () => {
    vi.stubGlobal("fetch", answering({ objectives: [{ key: "a", name: "Objective A", state: "lost", seen: null }] }));
    render(<Objectives round={45} side="defence" placement="aside-lead" />);
    await waitFor(() => expect(screen.getByText(t("mark.pending"))).toBeTruthy());
    expect(screen.queryByText(t("objective.unseen"))).toBeNull();
  });

  it("shows no tally before the round has its objectives", async () => {
    vi.stubGlobal("fetch", answering({ objectives: [] }));
    render(docked(<Objectives round={44} side="defence" placement="aside-lead" />));
    await waitFor(() => expect(screen.getAllByText(t("pane.objectives")).length).toBe(1));
    expect(screen.queryByText(t("objective.tally", { lost: 0, total: 0 }))).toBeNull();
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

  it("names the wargame and the 1:1 matchup in a pvp round, which has no problem", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      const body = url.endsWith("/rounds/45/") ? { round: 45, wargame: "board", matchup: "pvp" }
        : { matchup: "pvp", brief: { title: "Community board", summary: "", body: "" }, objectives };
      return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
    }));
    const { container } = render(docked(<Brief round={45} side="attack" placement="aside" />));
    expect(await screen.findByText(t("matchup.pvp"))).toBeTruthy();
    await waitFor(() => expect(container.querySelector(".card-head h2")?.textContent).toBe(t("pane.brief_pvp")));
    expect(screen.getByText(t("wargame.board"))).toBeTruthy();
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
    const untested = [1, 2, 3].map((n) => ({ case: `board-tool-${n}`, title: `도구 ${n}`, reason: "tool_case" }));
    render(<Untested untested={untested as Parameters<typeof Untested>[0]["untested"]} />);
    expect(screen.getAllByText(tFor("rule_test.untested", "tool_case"))).toHaveLength(1);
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
});

describe("FiredBadge", () => {
  const last = { at: "2026-01-01T00:00:00Z", status: null, run: 7, running: true, exit_code: null, stopped_by: null };
  it("shows a tool case running until its run ends, then how it ended", () => {
    const shown = render(<FiredBadge fired={last} refused={[403]} />);
    expect(shown.container.textContent).toBe(t("cases.tool_started"));
    shown.rerender(<FiredBadge fired={{ ...last, running: false, exit_code: 0 }} refused={[403]} />);
    expect(shown.container.textContent).toBe(t("cases.tool_ended"));
    shown.rerender(<FiredBadge fired={{ ...last, run: null, running: false, status: 403 }} refused={[403]} />);
    expect(shown.container.textContent).toBe("403");
  });

  it("says the platform stopped a tool because its origin was spent", () => {
    const shown = render(<FiredBadge fired={{ ...last, running: false, exit_code: 143, stopped_by: "origin_spent" }} refused={[403]} />);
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
    expect(await screen.findByText(t("r24.objective.responded", { mark: t("mark.yes") }))).toBeTruthy();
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

  it("says a deny only as what was done, and one line for objectives with the same reason", () => {
    const at = "2026-01-01T03:04:00Z";
    const missedSame = [{ why: "origin_spent_after_loss" as const, at, ip: "5.188.10.10", version: null, by: "deny" as const }];
    const base = { difficulty: 2, detected: true, responded: false, response_seconds: null, attributed_marker: null, penalty: false, responded_before_alert: false, window_actions: 2, window_origins: ["5.188.10.10"], detected_by: "SQLi", detected_by_rule: "942100" };
    const lost = [
      { ...base, key: "a", name: "A", missed: missedSame },
      { ...base, key: "b", name: "B", missed: missedSame },
      { ...base, key: "c", name: "C", responded: true, missed: undefined, responded_by: { kind: "origin_spent" as const, at, ip: "5.188.10.10", by: "deny" as const, version: null } },
    ];
    render(<ScoreReport score={{ ...score, pending: false, objectives: { lost, kept: [], weighted: 0 } }} />);
    const why = missedText(missedSame[0]!, { window_origins: ["5.188.10.10"] });
    expect(screen.getByText(`A, B: 첫 알림 룰 942100 SQLi · ${why}`)).toBeTruthy();
    expect(screen.getByText(`C: 첫 알림 룰 942100 SQLi · ${clock(at)}에 출발지 IP 5.188.10.10 deny함`)).toBeTruthy();
    expect(document.body.textContent).not.toMatch(/대응 [OX]인|탐지 [OX]인/);
    expect(document.body.textContent).not.toContain("이 공격을 막음");
  });

  it("says how many replayed attack requests a WAF version let through", () => {
    const said = missedText({ why: "version_did_not_refuse", at: "2026-01-01T03:04:00Z", ip: null, version: 2, attacks: 1196, attacks_refused: 1178 } as never, { window_origins: [] });
    expect(said).toContain("1,196건 가운데 18건이 통과함");
  });

  it("keeps each other version reason's own wording when it carries attack numbers, and times a deny by its version", () => {
    const early = missedText({ why: "version_before_alert", at: "2026-01-01T03:04:00Z", ip: null, version: 2, attacks: 0, attacks_refused: 0 } as never, { window_origins: [] });
    expect(early).toBe(t("missed.version_before_alert", { at: clock("2026-01-01T03:04:00Z"), version: 2, eul: "를" }));
    const late = missedText({ why: "version_after_loss", at: "2026-01-01T03:04:00Z", ip: null, version: 3, attacks: 4, attacks_refused: 1 } as never, { window_origins: [] });
    expect(late).not.toContain("통과함");
    const versionAt = "2026-01-01T03:01:00Z";
    const spent = missedText({ why: "other_origin_spent", at: "2026-01-01T03:04:00Z", ip: "5.188.10.10", version: 2, by: "deny", version_at: versionAt } as never, { window_origins: ["181.8.0.10"] });
    expect(spent.startsWith(clock(versionAt))).toBe(true);
    expect(respondedText({ kind: "origin_spent", at: "2026-01-01T03:04:00Z", ip: "5.188.10.10", by: "deny", version: 2, version_at: versionAt })).toBe(`${clock(versionAt)}에 출발지 IP 5.188.10.10 deny함`);
  });
});

describe("ScoreReport", () => {
  it("marks each objective taken or not with detection, response and response time, and shows no score, points or difficulty", () => {
    render(<ScoreReport score={score} />);
    expect(cellsOf("Board accounts, partial")).toEqual(["Board accounts, partial", t("mark.yes"), t("mark.yes"), t("mark.yes"), t("result.seconds", { seconds: "42" })]);
    expect(cellsOf("Board admin account")).toEqual(["Board admin account", t("mark.no"), "", "", ""]);
    expect(document.body.textContent).toContain(`${clock("2026-01-01T03:03:00Z")}에 출발지 IP 5.188.10.10 deny함`);
    expect(document.body.textContent).not.toContain("대응 O인");
    expect(document.body.textContent).not.toContain("막았거나");
    expect(document.body.textContent).not.toMatch(/점수|\d점|난이도/);
    expect(document.body.textContent).not.toMatch(/정탐|미탐|오탐|정상 통과/);
  });

  it("shows a pending mark instead of detection and response until the judge", () => {
    render(<ScoreReport score={{ ...score, pending: true }} />);
    const pending = t("mark.pending");
    expect(cellsOf("Board accounts, partial")).toEqual(["Board accounts, partial", t("mark.yes"), pending, pending, "—"]);
  });


  it("shows no detection mark for an objective lost under the penalty rule, which judged no detection", () => {
    const lost = [{ key: "board-auth-user-admin", name: "Board admin account", difficulty: 4, detected: false, responded: false, response_seconds: null, attributed_marker: null, penalty: true, responded_before_alert: false }];
    render(<ScoreReport score={{ ...score, objectives: { lost, kept: [], weighted: 4 } }} />);
    expect(cellsOf("Board admin account").slice(1, 3)).toEqual([t("objective.lost_by_penalty"), "—"]);
  });

  it("says why detection is X: no attack action before the loss, or none of them alerted", () => {
    const lost = [
      { key: "board-auth-user-partial", name: "Board accounts, partial", difficulty: 2, detected: false, responded: false, response_seconds: null, attributed_marker: null, penalty: false, responded_before_alert: false, window_actions: 0 },
      { key: "board-auth-user-admin", name: "Board admin account", difficulty: 4, detected: false, responded: false, response_seconds: null, attributed_marker: "m-1", penalty: false, responded_before_alert: false, window_actions: 3 },
    ];
    render(<ScoreReport score={{ ...score, objectives: { lost, kept: [], weighted: 6 } }} />);
    expect(document.body.textContent).toContain(`Board accounts, partial: ${t("r25.reason.undetected_no_action")}`);
    expect(document.body.textContent).toContain(`Board admin account: ${t("r25.reason.undetected_no_alert")}`);
  });

  it("says why response is X for a loss the defender did not answer, and names no penalty loss there", () => {
    const lost = [
      { key: "board-auth-user-partial", name: "Board accounts, partial", difficulty: 2, detected: true, responded: false, response_seconds: null, attributed_marker: "m-1", penalty: false, responded_before_alert: false, window_actions: 1, detected_by: "SQLi attempt - URI" },
      { key: "board-auth-user-full", name: "Board accounts, all", difficulty: 5, detected: false, responded: true, response_seconds: 3, attributed_marker: "m-2", penalty: false, responded_before_alert: false, window_actions: 1 },
      { key: "board-auth-user-admin", name: "Board admin account", difficulty: 4, detected: false, responded: false, response_seconds: null, attributed_marker: null, penalty: true, responded_before_alert: false },
    ];
    render(<ScoreReport score={{ ...score, pending: false, objectives: { lost, kept: [], weighted: 8.5 } }} />);
    expect(screen.getByText(`Board accounts, partial: 첫 알림 SQLi attempt - URI · ${t("r25.reason.unresponded")}`)).toBeTruthy();
    expect(screen.getByText(`Board accounts, all: ${t("r25.reason.undetected_no_alert")}`)).toBeTruthy();
    expect(document.body.textContent).not.toContain("Board admin account:");
  });

  it("says one specific reason per unanswered loss from the deny or WAF version that did not count", () => {
    const at = "2026-01-01T03:04:00Z";
    const lost = [
      { key: "board-auth-user-partial", name: "Board accounts, partial", difficulty: 2, detected: true, responded: false, response_seconds: null, attributed_marker: "m-1", penalty: false, responded_before_alert: false, window_actions: 2,
        window_origins: ["5.188.10.10"], missed: [{ why: "other_origin_spent" as const, at, ip: "181.8.0.10", version: null }, { why: "version_did_not_refuse" as const, at, ip: null, version: 3 }] },
      { key: "board-auth-user-admin", name: "Board admin account", difficulty: 4, detected: false, responded: false, response_seconds: null, attributed_marker: null, penalty: false, responded_before_alert: false, window_actions: 0,
        window_origins: [], missed: [{ why: "no_actions" as const, at: null, ip: null, version: null }] },
      { key: "board-auth-user-full", name: "Board accounts, all", difficulty: 5, detected: false, responded: false, response_seconds: null, attributed_marker: "m-2", penalty: false, responded_before_alert: false, window_actions: 1,
        window_origins: ["5.188.10.10"], missed: [] },
    ];
    render(<ScoreReport score={{ ...score, pending: false, objectives: { lost, kept: [], weighted: 22 } }} />);
    const other = t("missed.other_origin_spent", { at: clock(at), ip: "181.8.0.10", origins: "5.188.10.10", by: t("missed.by_either") });
    const version = t("missed.version_did_not_refuse", { at: clock(at), version: 3, eul: "을" });
    expect(screen.getByText(`Board accounts, partial: ${other} · ${version}`)).toBeTruthy();
    expect(screen.getByText(`Board admin account: ${t("r25.reason.undetected_no_action")} · ${t("missed.no_actions")}`)).toBeTruthy();
    expect(screen.getByText(`Board accounts, all: ${t("r25.reason.undetected_no_alert")} · ${t("missed.none")}`)).toBeTruthy();
    expect(document.body.textContent).not.toContain("대응 X인 Board accounts, partial: 공격자가 목표를 달성하기 전에 이 공격의");
    expect(document.body.textContent).not.toMatch(/\{(at|ip|version|origins)\}/);
  });

  it("puts the right object particle after a WAF version number", () => {
    const said = (version: number) => missedText({ why: "version_after_loss", at: "2026-01-01T03:04:00Z", ip: null, version }, { window_origins: [] });
    expect(said(2)).toContain("WAF 버전 2를 적용했지만");
    expect(said(3)).toContain("WAF 버전 3을 적용했지만");
    expect(said(10)).toContain("WAF 버전 10을 적용했지만");
  });

  it("names every missed reason the score can send in Korean", () => {
    for (const why of ["no_actions", "origin_spent_after_loss", "other_origin_spent", "version_before_alert", "version_before_attack", "version_did_not_refuse", "version_not_replayed", "version_after_loss"] as const) {
      expect(missedText({ why, at: "2026-01-01T03:04:00Z", ip: "5.188.10.10", version: 2 }, { window_origins: ["5.188.10.10"] })).toMatch(/[가-힣]/);
      expect(missedText({ why, at: "2026-01-01T03:04:00Z", ip: "5.188.10.10", version: 2 }, { window_origins: ["5.188.10.10"] })).not.toContain(why);
    }
  });

  it("says a WAF version applied too early did not stop this attack when its rule test did not refuse it", () => {
    const missed = (refused: boolean | undefined) => missedText({ why: "version_before_attack", at: "2026-01-01T03:04:00Z", ip: null, version: 2, refused_attack: refused } as never, { window_origins: [] });
    expect(missed(false)).toContain("WAF 버전 2를 적용했지만 이 공격을 막지 못함");
    expect(missed(true)).toBe(t("missed.version_before_attack", { at: clock("2026-01-01T03:04:00Z"), version: 2, eul: "를" }));
    expect(missed(undefined)).not.toContain("막지 못함");
  });

  it("names when and how each origin was lost in the origin table, and a hand-made switch as such", () => {
    expect(spentText({ spent_at: "2026-01-01T06:30:00Z", spent_by: "deny" })).toBe(`${clock("2026-01-01T06:30:00Z")} deny`);
    expect(spentText({ spent_at: "2026-01-01T06:30:00Z", spent_by: "player" })).toBe(`${clock("2026-01-01T06:30:00Z")} ${t("r23.result.spent_by.player")}`);
    expect(spentText({ spent_at: null, spent_by: null })).toBe("");
    render(<ScoreReport score={{ ...score, free_actions: { by_origin: [{ ip: "5.188.10.10", actions: 3, alerts: 1, refused: 0, cases: 0, case_alerts: 0, case_refused: 0, spent_at: "2026-01-01T06:30:00Z", spent_by: "deny" }, { ip: "181.8.0.10", actions: 1, alerts: 0, refused: 0, cases: 0, case_alerts: 0, case_refused: 0 }] } }} />);
    expect(cellsOf("5.188.10.10")).toEqual(["5.188.10.10", "3", "1", "0", `${clock("2026-01-01T06:30:00Z")} deny`]);
    expect(cellsOf("181.8.0.10")).toEqual(["181.8.0.10", "1", "0", "0", ""]);
  });

  it("says how many of the attacker's tool runs the WAF test does not send again", () => {
    render(<RuleTestSection engine="waf" stale={false} result={{ test: 731, ok: true, passed: true, failed_benign: [], untested_benign: [], denied_customers: [], errors: [], cases: [], untested: [], against_applied: [], attacker_requests: { replayed: 0, refused: 0, tool_runs: 3 } } as never} />);
    expect(screen.getByText(t("r25.rule_test.attacker_requests.tool_runs", { count: 3 }))).toBeTruthy();
  });

  it("names the deny or limit_req a missed spend used, and both only when the score does not say which", () => {
    const missed = (by: "deny" | "limit_req" | null) => missedText({ why: "origin_spent_after_loss", at: "2026-01-01T03:04:00Z", ip: "5.188.10.10", version: null, by }, { window_origins: [] });
    expect(missed("limit_req")).toContain("5.188.10.10에 limit_req를 걸었지만");
    expect(missed("deny")).not.toContain("limit_req");
    expect(missed(null)).toContain("deny나 limit_req");
  });

  it("says what earned each response O, one fact per line: the spent origin or the WAF version whose rule test refused the attack", () => {
    const at = "2026-01-01T03:05:00Z";
    expect(respondedText({ kind: "origin_spent", at, ip: "5.188.10.10", by: "limit_req", version: null })).toBe(`${clock(at)}에 출발지 IP 5.188.10.10에 limit_req 설정함`);
    expect(respondedText({ kind: "origin_spent", at, ip: "5.188.10.10", by: "deny", version: null })).toBe(`${clock(at)}에 출발지 IP 5.188.10.10 deny함`);
    expect(respondedText({ kind: "waf_version", at, ip: null, by: null, version: 2 })).toBe(`${clock(at)}에 적용한 WAF 버전 2가 룰 테스트에서 이 공격을 막음`);
    expect(respondedText({ kind: "waf_version", at, ip: null, by: null, version: 3 })).toContain("버전 3이 ");
    expect(respondedText({ kind: "origin_spent", at, ip: "5.188.10.10", by: "deny", version: null }, true)).toBe(`첫 알림 전인 ${clock(at)}에 출발지 IP 5.188.10.10 deny함`);
  });

  it("says the detection sentence once for every objective the same alert detected, with its rule id", () => {
    const lost = [
      { key: "a", name: "A", difficulty: 2, detected: true, responded: true, response_seconds: 3, attributed_marker: "m-1", penalty: false, responded_before_alert: false, window_actions: 1, detected_by: "SQLi", detected_by_rule: "942100" },
      { key: "b", name: "B", difficulty: 2, detected: true, responded: true, response_seconds: 3, attributed_marker: "m-1", penalty: false, responded_before_alert: false, window_actions: 1, detected_by: "SQLi", detected_by_rule: "942100" },
      { key: "c", name: "C", difficulty: 2, detected: true, responded: true, response_seconds: 3, attributed_marker: "m-2", penalty: false, responded_before_alert: false, window_actions: 1, detected_by: "XSS", detected_by_rule: "941100" },
    ];
    expect(reasonLines(lost).map((line) => line.text)).toEqual(["A, B: 첫 알림 룰 942100 SQLi", "C: 첫 알림 룰 941100 XSS"]);
  });

  it("gives no response reason while the score is pending", () => {
    const lost = [{ key: "board-auth-user-partial", name: "Board accounts, partial", difficulty: 2, detected: true, responded: false, response_seconds: null, attributed_marker: "m-1", penalty: false, responded_before_alert: false, window_actions: 1, detected_by: "SQLi attempt - URI" }];
    render(<ScoreReport score={{ ...score, pending: true, objectives: { lost, kept: [], weighted: 2 } }} />);
    const said = document.body.textContent ?? "";
    expect(said).not.toContain(t("r25.reason.unresponded"));
    expect(said).not.toContain("SQLi attempt - URI");
  });

  it("gives no reason for an X while pending, for a detected loss, or for a score kept before the count existed", () => {
    const lost = [
      { key: "board-auth-user-partial", name: "Board accounts, partial", difficulty: 2, detected: false, responded: false, response_seconds: null, attributed_marker: null, penalty: false, responded_before_alert: false },
      { key: "board-auth-user-admin", name: "Board admin account", difficulty: 4, detected: true, responded: false, response_seconds: null, attributed_marker: "m-1", penalty: false, responded_before_alert: false, window_actions: 3 },
    ];
    render(<ScoreReport score={{ ...score, objectives: { lost, kept: [], weighted: 6 } }} />);
    const said = document.body.textContent ?? "";
    expect(said).not.toContain(t("r25.reason.undetected_no_action"));
    expect(said).not.toContain(t("r25.reason.undetected_no_alert"));
  });

  it("titles the free actions per origin", () => {
    render(<ScoreReport score={score} />);
    expect(screen.getByText(t("result.free_title"))).toBeTruthy();
  });

  it("counts the attacker's case runs in each origin's actions, so a round with only case runs is no empty table", () => {
    const by_origin = [{ ip: "5.188.10.10", actions: 0, alerts: 0, refused: 0, cases: 4, case_alerts: 3, case_refused: 2 }];
    render(<ScoreReport score={{ ...score, free_actions: { by_origin } }} />);
    expect(document.querySelector(".empty")).toBeNull();
    expect(cellsOf("5.188.10.10").slice(1)).toEqual(["4", "3", "2"]);
  });


  it("counts the free actions per origin", () => {
    render(<ScoreReport score={score} />);
    expect(screen.getByRole("columnheader", { name: t("result.actions") })).toBeTruthy();
    expect(cellsOf("5.188.10.10")[1]).toBe("998");
    expect(cellsOf("181.8.0.10")[1]).toBe("12");
    expect(document.body.textContent).not.toContain("one_case_one_decision");
  });
});

describe("free actions labels", () => {
  it("counts actions, not requests, and names the blocked column as alerts, since one tool run draws thousands", () => {
    render(<ScoreReport score={score} />);
    expect(t("result.actions")).toBe("행동");
    expect(screen.getByRole("columnheader", { name: t("result.refused_alerts") })).toBeTruthy();
    expect(screen.queryByRole("columnheader", { name: t("col.blocked") })).toBeNull();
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

describe("Map drawing", () => {
  const tone = (fill: string, ink: string) => ({ fill, ink });
  const palette = {
    tones: { internet: tone("#f1", "#i1"), dmz: tone("#f2", "#i2") }, outside: tone("#fff", "#000"), card: "#fff", link: "#888", lit: "#00f",
    ink: "#111", address: "#666", sans: "sans", text: 14, zoneText: 15, addressText: 12, nameLine: 20, addressLine: 17, boxPadX: 16, boxPadY: 12,
    boxRadius: 16, zoneRadius: 24, zonePad: 16, titleGap: 16, routeRadius: 12, switchSize: 8, litOpacity: 0.25, litPad: 4, linkWidth: 1.5, litWidth: 2,
    measure: (text: string) => text.length * 8,
  } as Palette;
  const map = {
    zones: [{ id: "internet", caption: "internet", subnet: "", box: [-56, -56, 280, 85] as [number, number, number, number] }],
    nodes: [
      { id: "switch:internet", kind: "switch", zone: "internet", x: 224, y: 0 },
      { id: "kali", kind: "kali", name: "kali", x: 0, y: 0 },
      { id: "router", kind: "router", name: "router", x: 440, y: 0 },
      { id: "address:router:switch:internet", kind: "address", text: "121.134.88.42", x: 408, y: -13 },
      { id: "address:router:switch:dmz", kind: "address", text: "10.30.0.1", x: 472, y: -13 },
    ],
    edges: [{ id: "link:router:switch:internet", kind: "link", source: "router", target: "switch:internet", end: [0, -26] as [number, number] }],
  };

  it("declares every map token it reads", () => {
    const tokens = readFileSync("src/theme/tokens.css", "utf-8");
    const read = new Set(readFileSync("src/panes/Map.tsx", "utf-8").match(/--map-[\w-]+/g));
    expect([...read].filter((name) => !tokens.includes(`${name}:`) && !name.endsWith("-"))).toEqual([]);
  });

  it("draws a device as a filled box in its zone's colours with its addresses inside, and no icon", () => {
    const drawn = elementsOf(map, palette);
    const byId = (id: string) => drawn.find((one) => one.data.id === id)!;
    expect(byId("kali").data).toMatchObject({ fill: "#f1", ink: "#i1", label: "Kali" });
    expect(byId("router").data).toMatchObject({ fill: "#fff", ink: "#000" });
    expect(byId("addresses:router").data.label).toBe("121.134.88.42\n10.30.0.1");
    expect(byId("router").data.width).toBe(13 * 8 + 2 * 16);
    expect(byId("router").data.height).toBe(20 + 2 * 17 + 2 * 12);
    expect(drawn.some((one) => "symbol" in one.data)).toBe(false);
    expect(drawn.find((one) => String(one.data.id).startsWith("address:"))).toBeUndefined();
    expect(byId("link:router:switch:internet").data.end).toBe("outside-to-node");
  });

  it("grows a zone card to hold its boxes under a title band", () => {
    const drawn = elementsOf(map, palette);
    const zone = drawn.find((one) => one.data.id === "zone:internet")!;
    const kali = drawn.find((one) => one.data.id === "kali")!;
    const top = zone.position!.y - Number(zone.data.height) / 2;
    expect(top).toBeLessThanOrEqual(kali.position!.y - Number(kali.data.height) / 2 - 16 - (16 * 1.5 + 20) + 0.001);
    const title = drawn.find((one) => one.data.id === "title:internet")!;
    expect(title.position!.y).toBeGreaterThan(top);
    expect(title.data.label).toBe(t("topology.zone.internet"));
  });

  it("scales no further than keeps the zone cards apart", () => {
    const two = {
      zones: [
        { id: "web", caption: "web", subnet: "", box: [0, 0, 200, 100] as [number, number, number, number] },
        { id: "db", caption: "database", subnet: "", box: [230, 0, 430, 100] as [number, number, number, number] },
      ],
      nodes: [{ id: "a", kind: "server", name: "a-very-long-server-name", x: 100, y: 50 }, { id: "b", kind: "database", name: "b", x: 330, y: 50 }],
      edges: [],
    };
    expect(fittingScale(two, palette, 1.5)).toBeLessThan(1.5);
    expect(fittingScale(map, palette, 1.5)).toBe(1.5);
  });

  const twoRows = {
    zones: [
      { id: "dmz", caption: "dmz", subnet: "", box: [100, -50, 300, 80] as [number, number, number, number] },
      { id: "web", caption: "web", subnet: "", box: [-400, 200, -100, 500] as [number, number, number, number] },
      { id: "mgmt", caption: "mgmt", subnet: "", box: [-700, 300, -450, 500] as [number, number, number, number] },
    ],
    nodes: [
      { id: "waf", kind: "waf", name: "waf", zone: "dmz", x: 200, y: 0 },
      { id: "sensor:ids", kind: "sensor", zone: "web", x: -300, y: 250 },
      { id: "switch:mgmt", kind: "switch", zone: "mgmt", x: -500, y: 400 },
      { id: "address:kali:switch:internet", kind: "address", text: "5.188.10.10", x: 0, y: 0 },
    ],
    edges: [
      { id: "link:waf:sensor:ids", kind: "link", source: "waf", target: "sensor:ids", start: [22, 26] as [number, number], end: [0, -26] as [number, number], route: [[222, 150], [-300, 150]] as Array<[number, number]> },
      { id: "link:waf:switch:mgmt", kind: "link", source: "waf", target: "switch:mgmt", start: [-22, 26] as [number, number], end: [0, -26] as [number, number], route: [[178, 120], [-500, 120]] as Array<[number, number]> },
    ],
  };

  it("puts the lower zones under the WAF so its link to the IDS drops straight, and bends the other link once between the rows", () => {
    const drawn = elementsOf(twoRows, palette);
    const byId = (id: string) => drawn.find((one) => one.data.id === id)!;
    expect(byId("sensor:ids").position!.x).toBe(222);
    expect(byId("link:waf:sensor:ids").classes).toBe("link");
    const bent = byId("link:waf:switch:mgmt");
    expect(bent.classes).toBe("link routed");
    expect(bent.data.weights).toHaveLength(2);
    expect(byId("zone:mgmt").position!.x).toBeLessThan(byId("zone:web").position!.x);
  });

  it("never draws the map text smaller than its set size when it fits the map", () => {
    const chosen = fitted(twoRows, palette, 958, 615);
    expect(chosen.scale).toBeGreaterThanOrEqual(1);
  });

  it("shows Kali's address only to the attacker", () => {
    expect(asMap(twoRows, "defence")!.nodes.some((node) => node.id.startsWith("address:kali:"))).toBe(false);
    expect(asMap(twoRows, "attack")!.nodes.some((node) => node.id.startsWith("address:kali:"))).toBe(true);
  });

  it("scales boxes and text up when the fit would shrink them, up to one and a half", () => {
    expect(readableScale(1.2)).toBe(1);
    expect(readableScale(0.8)).toBe(1.25);
    expect(readableScale(0.4)).toBe(1.5);
    const rules = stylesOf(palette, 1.5) as unknown as Array<{ selector: string; style: Record<string, unknown> }>;
    const rule = (selector: string) => rules.find((one) => one.selector === selector)?.style ?? {};
    expect(rule("node.device")).toMatchObject({ "corner-radius": 24, "background-color": "data(fill)", "border-width": 0 });
    expect(rule("node.zone")).toMatchObject({ "corner-radius": 36, "background-color": "#fff", "border-width": 0 });
    expect(rule("node.zone-title")).toMatchObject({ "font-size": 22.5, "font-weight": 700 });
    expect(rule("edge")).toMatchObject({ width: 2.25, "line-color": "#888" });
    expect(rules.filter((one) => "line-style" in one.style || "line-dash-pattern" in one.style)).toEqual([]);
  });
});

describe("a segment heading", () => {
  it("moves off a line that drops into its segment and stays put when none crosses it", () => {
    const zone = { id: "mgmt", caption: "mgmt", subnet: "172.29.0.0/24", box: [0, 0, 200, 100] as [number, number, number, number] };
    expect(headingMiddle(zone, 80, [120], 16)).toBe(64);
    expect(headingMiddle(zone, 80, [190], 16)).toBe(100);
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
      if (url.includes("/defence/state/")) return reply({ phase });
      return reply({ space_url: "/kibana/s/r7/app/discover" });
    }));
    render(<Kibana round={7} side="defence" placement="main" />);
    await waitFor(() => expect(urls.some((url) => url.includes("/defence/state/"))).toBe(true));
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

  it("shows the current text of each file, the version history with where it came from, and checks only the changed file", async () => {
    document.cookie = "cr_csrf=token";
    const sent = wafAnswering(true);
    render(<Waf round={7} side="defence" placement="main" />);

    const editor = await screen.findByLabelText("crs-setup.conf");
    expect((editor as HTMLTextAreaElement).value).toBe("deny all;\n");
    expect(await screen.findByText(t("versions.source.terminal"))).toBeTruthy();
    expect(screen.getByText("9be1c04f7a3d")).toBeTruthy();
    expect(screen.queryByText(t("waf.not_running"))).toBeNull();

    fireEvent.input(editor, { target: { value: "deny 203.0.113.9;\n" } });
    fireEvent.click(screen.getByText(t("rules.check")));

    await waitFor(() => expect(sent.length).toBe(1));
    expect(sent[0]?.url).toContain("/api/rounds/7/defence/waf/check/");
    expect(sent[0]?.body).toEqual({ files: { [SETUP]: "deny 203.0.113.9;\n" } });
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
    else await waitFor(() => expect(screen.getByText(t("rule_test.failed_benign.waf", { cases: "board-normal-search" }))).toBeTruthy());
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

    expect(await screen.findByText(t("rule_test.numbered", { test: 11 }))).toBeTruthy();
    await waitFor(() => expect((screen.getByText(t("rules.apply")).closest("button") as HTMLButtonElement).disabled).toBe(false));
  });

  it("shows no old mode notice or edited mark between an apply and the fresh read of the WAF", async () => {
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

    await waitFor(() => expect(screen.getByText(t("waf.reading_applied"))).toBeTruthy());
    expect(screen.queryByText(t("waf.rule_engine.detection_only"))).toBeNull();
    expect(document.body.textContent).not.toContain(t("waf.file.edited"));

    landFresh();
    expect(await screen.findByText(t("waf.rule_engine.on"))).toBeTruthy();
    expect(screen.queryByText(t("waf.reading_applied"))).toBeNull();
  });

  it("does not tell the learner to switch the mode in an ended round", async () => {
    wafAnswering(true);
    const answered = vi.mocked(fetch).getMockImplementation()!;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input).endsWith("/defence/state/")) {
        return new Response(JSON.stringify({ phase: "ended" }), { status: 200, headers: { "Content-Type": "application/json" } });
      }
      return answered(input, init);
    }));
    render(<Waf round={13} side="defence" placement="main" />);

    expect(await screen.findByText(t("rules.round_ended"))).toBeTruthy();
    expect(document.body.textContent).not.toContain("차단하지 않았");
    expect(document.body.textContent).not.toContain("번 버전을 적용했습니다");
    expect(screen.queryByText(t("waf.rule_engine.detection_only"))).toBeNull();
  });

  it("says when the files on the WAF are not the recorded version", async () => {
    wafAnswering(false);
    render(<Waf round={7} side="defence" placement="main" />);

    expect(await screen.findByText(t("waf.not_running"))).toBeTruthy();
  });
});

describe("RuleTestTable", () => {
  it("names an attack row the attacker sent as an attack and one replayed only from probes as probes", () => {
    render(<RuleTestTable cases={[
      { case: "board-sqli-search", malicious: true, alerted: true, refused: true, corroborated: true, recorded_run: false, sent: true, alerts: [] },
      { case: "board-xss", malicious: true, alerted: true, refused: true, corroborated: true, recorded_run: false, sent: false, alerts: [] },
    ]} />);
    expect(cellsOf("board-sqli-search")[1]).toBe(t("case_kind.attack"));
    expect(cellsOf("board-xss")[1]).toBe(t("r25.case_kind.probe"));
  });

  it("says what a replayed tool case is and what probes are, as the WAF test does", () => {
    render(<RuleTestTable cases={[{ case: "board-sqli-orderby-sqlmap", malicious: true, alerted: true, refused: null, corroborated: true, recorded_run: true, sent: false, alerts: [{ rule: "2006445", signature: "ET WEB_SERVER SQL Injection" }] }]} />);
    expect(document.body.textContent).toContain(t("rule_test.recorded_run_lead"));
    expect(t("rule_test.recorded_run_lead")).toContain("probes");
  });

  it("opens a refused row to the request the WAF refused, as it was recorded", () => {
    render(<RuleTestTable cases={[{ case: "board-normal-search-with-apostrophe", malicious: false, alerted: true, refused: true, corroborated: null, recorded_run: false, sent: false, alerts: [], request: { method: "GET", host: "board.com", path: "/search/?q=O%27Reilly", body: null } }]} />);
    expect(screen.getByText(t("rule_test.refused_request"))).toBeTruthy();
    expect(document.body.textContent).toContain("GET /search/?q=O%27Reilly");
    expect(document.body.textContent).toContain("Host: board.com");
  });

  it("folds repeated alerts of one rule into one line with a count", () => {
    const alert = { rule: "942100", signature: "SQL Injection Attack Detected via libinjection" };
    render(<RuleTestTable cases={[{ case: "board-sqli-search", malicious: true, alerted: true, refused: true, corroborated: true, recorded_run: false, sent: false, alerts: [alert, alert, alert, { rule: "949110", signature: "Inbound Anomaly Score Exceeded" }] }]} />);
    expect(screen.getAllByText("942100").length).toBe(1);
    expect(screen.getByText(t("rule_test.alert_times", { count: 3 }))).toBeTruthy();
    expect(screen.getByText("949110")).toBeTruthy();
  });

  it("says what the signature must contain when it does not match the case", () => {
    render(<RuleTestTable cases={[{ case: "corp-role", malicious: true, alerted: true, refused: false, corroborated: false, expect: "[administrator]", recorded_run: false, sent: false, alerts: [{ rule: "10001", signature: "wp_capabilities injection" }] }]} />);
    expect(screen.getByText(t("corroborated.expect", { expect: "[administrator]" }))).toBeTruthy();
  });

  it("leaves the signature match blank for a row that drew no alert, whatever the API says", () => {
    render(<RuleTestTable cases={[
      { case: "board-sqli-orderby", malicious: true, alerted: false, refused: null, corroborated: false, recorded_run: false, sent: false, alerts: [] },
      { case: "board-normal-search", malicious: false, alerted: false, refused: null, corroborated: null, recorded_run: false, sent: false, alerts: [] },
    ]} />);
    expect(screen.queryByText(t("corroborated.no"))).toBeNull();
    expect(screen.queryByText(t("corroborated.yes"))).toBeNull();
  });

  it("says per case whether the WAF refused it and whether the IDS alerted on it", () => {
    render(<RuleTestTable cases={[
      { case: "board-sqli-search", malicious: true, alerted: true, refused: true, corroborated: true, recorded_run: false, sent: false, alerts: [] },
      { case: "board-normal-search", malicious: false, alerted: false, refused: false, corroborated: null, recorded_run: false, sent: false, alerts: [] },
      { case: "board-xss", malicious: true, alerted: true, refused: null, corroborated: true, recorded_run: false, sent: false, alerts: [] },
      { case: "board-normal-sort", malicious: false, alerted: false, refused: null, corroborated: null, recorded_run: false, sent: false, alerts: [] },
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
    expect(lootClosedText({ ...state, phase: "ended", end_reason: "time_limit" } as never, at(-1)))
      .toBe(t("loot.closed.ended", { reason: tFor("end_reason", "time_limit") }));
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
      if (url.endsWith("/defence/state/")) return reply({ phase: "ended" });
      if (url.endsWith("/versions/")) return reply([]);
      if (url.includes("/tests/")) return reply(test);
      return reply(rulesBody);
    }));
  }

  it("says only that the round ended, with no step to take, on the IDS pane", async () => {
    endedAnswering({ text: rules, version: 1, recorded: false, tested: 9 },
      { test: 9, ok: true, passed: true, failed_benign: [], untested_benign: [], errors: [], cases: [], untested: [], against_applied: [] });
    render(<IdsRules round={81} side="defence" placement="main" />);
    expect(await screen.findByText(t("rules.round_ended"))).toBeTruthy();
    expect(await screen.findByText(t("rule_test.passed.ended.ids"))).toBeTruthy();
    const text = document.body.textContent ?? "";
    for (const key of ["ids.not_running", "ids.not_running.failed", "ids.not_running.untested", "ids.terminal_note"] as const) {
      expect(text).not.toContain(t(key));
    }
  });

  it("says only that the round ended, with no step to take, on the WAF pane", async () => {
    endedAnswering({ files: [{ path: "/etc/waf/crs-setup.conf", text: "deny all;\n" }], sha: "9be1c04f7a3d2e58aa", version: 2, recorded: false, rule_engine: "On" }, {});
    render(<Waf round={82} side="defence" placement="main" />);
    expect(await screen.findByText(t("rules.round_ended"))).toBeTruthy();
    const editor = await screen.findByLabelText("crs-setup.conf");
    fireEvent.input(editor, { target: { value: "deny 203.0.113.9;\n" } });
    const text = document.body.textContent ?? "";
    for (const key of ["waf.not_running", "rules.apply_needs_test", "waf.terminal_note"] as const) {
      expect(text).not.toContain(t(key));
    }
  });
});

describe("rule test counters", () => {
  const replayed = [
    { case: "board-sqli-search", malicious: true, alerted: false, refused: null, corroborated: null, recorded_run: false, sent: false, alerts: [] },
    { case: "board-normal-search", malicious: false, alerted: false, refused: null, corroborated: null, recorded_run: false, sent: false, alerts: [] },
  ];

  it("shows no counters when the engine refused the rules", () => {
    render(<RuleTestSection engine="ids" stale={false} result={{ test: 5, ok: false, passed: false, failed_benign: [], untested_benign: [], errors: [], cases: replayed, untested: [], against_applied: [] } as never} />);
    expect(screen.getByText(t("rule_test.failed_engine"))).toBeTruthy();
    expect(document.body.textContent).not.toContain(t("rule_test.count.attack_alerted"));
    expect(document.body.textContent).not.toContain(t("rule_test.count.benign_alerted"));
  });

  it("names the cases it counts in full, attack cases and benign cases", () => {
    render(<RuleTestSection engine="ids" stale={false} result={{ test: 6, ok: true, passed: true, failed_benign: [], untested_benign: [], errors: [], cases: replayed, untested: [], against_applied: [] } as never} />);
    expect(screen.getByText(t("rule_test.count.attack_alerted"))).toBeTruthy();
    for (const key of ["rule_test.count.attack_refused", "rule_test.count.attack_alerted"] as const) expect(t(key)).toMatch(/공격$/);
    for (const key of ["rule_test.count.benign_refused", "rule_test.count.benign_alerted"] as const) expect(t(key)).toMatch(/정상 요청$/);
    expect(t("rule_test.corroborated_lead")).not.toContain("불일치인");
  });
});

describe("WAF test of the attacker's own requests", () => {
  it("says how many of the attacker's requests the WAF test sent again and how many it refused", () => {
    render(<RuleTestSection engine="waf" stale={false} result={{ test: 727, ok: true, passed: true, failed_benign: [], untested_benign: [], denied_customers: [], errors: [], cases: [], untested: [], against_applied: [], attacker_requests: { replayed: 738, refused: 720 } } as never} denies />);
    expect(screen.getByText(t("rule_test.count.attacker_refused"))).toBeTruthy();
    expect(screen.getByText("720/738")).toBeTruthy();
    expect(document.body.textContent).not.toContain("738건");
    expect(screen.getByText(t("rule_test.attacker_requests.deny"))).toBeTruthy();
    expect(document.body.textContent).not.toContain(t("r25.rule_test.attacker_requests.tool_runs", { count: 0 }));
  });

  it("says the test does not check a deny whenever the files carry one, replayed requests or not", () => {
    render(<RuleTestSection engine="waf" stale={false} denies result={{ test: 730, ok: true, passed: true, failed_benign: [], untested_benign: [], denied_customers: [], errors: [], cases: [], untested: [], against_applied: [], attacker_requests: { replayed: 0, refused: 0 } } as never} />);
    expect(screen.getByText(t("rule_test.attacker_requests.deny"))).toBeTruthy();
    expect(deniesAddress({ "defence.conf": "location / {\n  deny 5.188.10.10;\n}" })).toBe(true);
    expect(deniesAddress({ "defence.conf": "# nothing\nlimit_req zone=one;" })).toBe(false);
  });

  it("says nothing about the attacker's requests when the attacker has sent none", () => {
    render(<RuleTestSection engine="waf" stale={false} result={{ test: 728, ok: true, passed: true, failed_benign: [], untested_benign: [], denied_customers: [], errors: [], cases: [], untested: [], against_applied: [], attacker_requests: { replayed: 0, refused: 0 } } as never} />);
    expect(screen.queryByText(t("rule_test.attacker_requests.deny"))).toBeNull();
    expect(screen.queryByText(t("rule_test.count.attacker_refused"))).toBeNull();
  });

  it("shows nothing about the attacker's requests on an IDS test", () => {
    render(<RuleTestSection engine="ids" stale={false} result={{ test: 729, ok: true, passed: true, failed_benign: [], untested_benign: [], errors: [], cases: [], untested: [], against_applied: [], attacker_requests: { replayed: 0, refused: 0 } } as never} />);
    expect(screen.queryByText(t("rule_test.attacker_requests.deny"))).toBeNull();
  });
});

describe("IdsRules", () => {
  it("sends the learner to reload only after a passed test and otherwise to fix and pass the test first", () => {
    expect(notRunningKey({ result: { passed: true }, stale: false, applicable: true })).toBe("ids.not_running");
    expect(notRunningKey({ result: { passed: false }, stale: false, applicable: false })).toBe("ids.not_running.failed");
    expect(notRunningKey({ result: { passed: true }, stale: true, applicable: false })).toBe("ids.not_running.untested");
    expect(notRunningKey({ result: undefined, stale: false, applicable: false })).toBe("ids.not_running.untested");
    expect(t("ids.not_running.failed")).not.toContain("reload하면");
  });

  it("puts each Suricata error line of a refused rule on its own line", () => {
    render(<RuleProblems problems={[
      { path: "text", code: "suricata_syntax", line: 15, message: "E: detect: error parsing signature" },
      { path: "text", code: "suricata_syntax", message: "E: suricata: Loading signatures failed." },
    ]} />);
    const first = screen.getByText(/E: detect: error parsing signature/);
    const second = screen.getByText("E: suricata: Loading signatures failed.");
    expect(first.parentElement).toBe(second.parentElement);
    expect(first.parentElement?.className).toBe("stack-sm");
  });

  it("names both the benign case refused and the customer denied by one WAF test", () => {
    render(<RuleTestSection engine="waf" stale={false} result={{ test: 627, ok: true, passed: false, failed_benign: ["board-normal-search"], untested_benign: [], denied_customers: ["175.192.0.11"], errors: [], cases: [], untested: [], against_applied: [], mistake: { kinds: ["benign_refused", "customer_denied"], counted: true, left: 0 } } as never} />);
    const said = document.body.textContent ?? "";
    expect(said).toContain("board-normal-search");
    expect(said).toContain("175.192.0.11");
  });

  it("names both kinds of one counted mistake in the chances left", () => {
    const said = mistakeText({ kinds: ["benign_refused", "customer_denied"], engine: "waf", test: 627, at: "2026-12-01T15:47:00Z",
      cases: [{ case: "board-normal-search", title: "작은따옴표가 들어간 일반 검색" }], addresses: ["175.192.0.11"] });
    expect(said).toContain("작은따옴표가 들어간 일반 검색");
    expect(said).toContain("175.192.0.11");
  });

  it("words a failed IDS test as alerting on a benign case, not blocking it", () => {
    render(<RuleTestSection engine="ids" stale={false} result={{ test: 4, ok: true, passed: false, failed_benign: ["board-normal-search"], untested_benign: [], denied_customers: [], errors: [], cases: [], untested: [], against_applied: [] } as never} />);
    const said = document.body.textContent ?? "";
    expect(said).toContain("알림을 냈습니다");
    expect(said).not.toMatch(/막았|차단했/);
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

    expect(await screen.findByText(t("rule_test.numbered", { test: 9 }))).toBeTruthy();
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
      expect(await screen.findByText(t("r20.rules.testing.ids"))).toBeTruthy();
      expect(screen.getByText((text) => text === t("r20.rules.testing_elapsed", { seconds: Number(/\d+/.exec(text)?.[0] ?? -1) }))).toBeTruthy();
      expect(screen.queryByText(t("rule_test.numbered", { test: 12 }))).toBeNull();
      await vi.advanceTimersByTimeAsync(RUNNING_TEST_READ_EVERY_MS);
      expect(await screen.findByText(t("rule_test.numbered", { test: 12 }))).toBeTruthy();
      expect(screen.queryByText(t("r20.rules.testing.ids"))).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it("reads the sensor's rules again before a test and does not test text the terminal has changed", async () => {
    let sensor = "alert http any any -> any any (msg:\"one\"; sid:1000001;)\n";
    const tested: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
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
    expect(await screen.findByText(t("ids.reread"))).toBeTruthy();
    expect(tested).toEqual([]);
    fireEvent.click(screen.getByRole("button", { name: t("rules.test") }));
    await waitFor(() => expect(tested).toEqual([sensor]));
  });

  it("turns the test button off once the round has ended instead of waiting for a 409", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      const reply = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
      if (url.includes("/events/")) return reply({ events: [], next: 0 });
      if (url.endsWith("/versions/")) return reply([]);
      if (url.endsWith("/defence/state/")) return reply({ phase: "ended" });
      return reply({ text: "alert http any any -> any any (msg:\"one\"; sid:1000001;)\n", version: 1, recorded: true });
    }));
    render(<IdsRules round={53} side="defence" placement="main" />);
    expect(await screen.findByText(t("rules.round_ended"))).toBeTruthy();
    expect(screen.getByRole("button", { name: t("rules.test") }).hasAttribute("disabled")).toBe(true);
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

describe("IdsRules after a terminal reload", () => {
  it("reads the sensor's rules again while they differ from the last applied version, until it is recorded", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    let recorded = false;
    let reads = 0;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      const reply = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
      if (url.includes("/events/")) return reply({ events: [], next: 0 });
      if (url.endsWith("/versions/")) return reply([]);
      if (url.endsWith("/defence/state/")) return reply({ phase: "running" });
      reads += 1;
      return reply({ text: "alert http any any -> any any (msg:\"one\"; sid:1000001;)\n", version: 1, recorded });
    }));
    render(<IdsRules round={62} side="defence" placement="main" />);
    expect(await screen.findByText(t("ids.not_running.untested"))).toBeTruthy();
    recorded = true;
    await vi.advanceTimersByTimeAsync(UNRECORDED_REREAD_MS);
    await waitFor(() => expect(screen.queryByText(t("ids.not_running.untested"))).toBeNull());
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

describe("RoundHeader players", () => {
  it("says how the opponent bot's run ended", () => {
    const facts = playerFacts([
      { side: "attack", client: "bot", username: null, bot_name: "claude-code", step: "2", bot_run: "failed", left_of_round_s: null },
      { side: "defence", client: "human", username: "learner-one", bot_name: "", step: "", bot_run: null, left_of_round_s: null },
    ]);
    expect(facts[0]?.value).toBe(`${t("round.player_bot", { name: tFor("bot_step", "2") })} · ${tFor("bot_run", "failed")}`);
    expect(facts[1]?.value).toBe("learner-one");
  });

  it("says when the opponent bot stopped before the round ended", () => {
    const facts = playerFacts([
      { side: "attack", client: "bot", username: null, bot_name: "claude-code", step: "2", bot_run: "finished", left_of_round_s: 600 } as Parameters<typeof playerFacts>[0][number],
    ]);
    expect(facts[0]?.value).toBe(`${t("round.player_bot", { name: tFor("bot_step", "2") })} · ${tFor("bot_run", "finished")} · ${t("bot.stopped_early")}`);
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
  it("names the wargame in Korean beside its id", () => {
    expect(wargameLabel([{ id: "board", title: "Board" } as Parameters<typeof wargameLabel>[0][number]], "board")).toBe(`${t("wargame.board")} · board`);
  });
});

describe("applied version note", () => {
  const version = { version: 1, applied_at: "2026-11-20T09:00:00Z", tested: null, same_as_tested: false, sha: "abc", source: "setup" as const };

  it("calls the round-start version the starting rules, not an untested change", () => {
    expect(versionNoteKey(version)).toBe("versions.starting_rules");
    expect(versionNoteKey({ ...version, version: 2, source: "terminal" })).toBe("versions.untested");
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
    const page = render(<SiteFrame src="/site/12/board.com/" title="site" frameRef={{ current: null }} onLoad={() => undefined} waiting={t("site.opening")} />);
    expect(screen.getByRole("status").textContent).toBe(t("site.opening"));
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

  it("puts 첫 알림 전 in the response time cell when the response came before the first alert", () => {
    const lost = [{ key: "a", name: "A", difficulty: 2, detected: true, responded: true, response_seconds: null, attributed_marker: null, penalty: false, responded_before_alert: true,
      responded_by: { kind: "origin_spent" as const, at: "2026-01-01T03:04:00Z", ip: "5.188.10.10", by: "deny" as const, version: null } }];
    render(<ScoreReport score={{ ...score, pending: false, objectives: { lost, kept: [], weighted: 0 } }} />);
    expect(screen.getByText(t("r26.result.before_first_alert"))).toBeTruthy();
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

  it("shows no current IP before the round has given one", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => reply(String(input).includes("/events/") ? { events: [], next: 0 }
      : { phase: "created", origins: [], remaining: { left: 0, total: 0, origin: null } })));
    render(<Origins round={9} side="attack" placement="aside" />);
    await screen.findByText(t("origins.before_start"));
    expect(screen.queryByText(t("origins.current"))).toBeNull();
  });

  it("says the Kibana pane is closed once the round has ended, instead of a blank frame", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => reply(String(input).includes("/events/") ? { events: [], next: 0 } : { phase: "ended" })));
    render(<Kibana round={9} side="defence" placement="main" />);
    expect(await screen.findByText(t("r26.kibana.closed"))).toBeTruthy();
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
