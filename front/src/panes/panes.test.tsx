import { RoundHeader } from "../console/RoundHeader";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { score } from "../../mock/fixtures/result";
import { clock } from "../format";
import { AsideDock } from "../console/AsideDock";
import { t, tFor } from "../strings";
import { ConfirmButton, KeptPane } from "../ui";
import { inLastMinute, opponentFacts, shownPhase, timeLeft } from "../console/RoundHeader";
import { FiredState } from "./AttackCases";
import { Brief } from "./Brief";
import { shellStateOf, TerminalDefence } from "./Terminal";
import { mistakeLines } from "./Mistakes";
import { fallenNames, lootClosedText } from "./Loot";
import { READABLE_TEXT_PX, asMap, nodeLabel, readableSizes, sharedScale, stylesOf, zoneCaption, type Palette } from "./Map";
import { readdirSync, readFileSync } from "node:fs";
import { objectiveLossLabel, Objectives, objectivesChanged } from "./Objectives";
import { Kibana, presetKibana } from "./Kibana";
import { RuleVersions, versionNoteKey } from "./RuleVersions";
import { judgeWaitText, Score, SCORE_PENDING_READ_EVERY_MS, ScoreReport, spentText } from "./Score";
import { objectiveNamesOf, wargameLabel } from "./staff/catalog";
import { objectiveLabel } from "./staff/RoundSetupEditor";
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
    expect(screen.getByText(t("r24.objective.detected", { mark: t("mark.no") }))).toBeTruthy();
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
    expect(screen.queryByText(t("r24.objective.detected", { mark: t("mark.no") }))).toBeNull();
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
    expect(screen.queryByText(t("score.pending"))).toBeNull();
    expect(screen.queryByText(t("r24.objective.detected", { mark: t("mark.no") }))).toBeNull();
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
    expect(await screen.findByText(t("r24.objective.detected", { mark: t("mark.yes") }))).toBeTruthy();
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
    expect(document.body.textContent).not.toContain(t("score.pending"));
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
    expect(t("r40.result.rule_refused")).toBe(t("r32.debrief.fact.blocked"));
    expect(t("r40.result.denied")).toBe(t("r40.debrief.fact.denied"));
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
      expect(svg).not.toMatch(/stroke-width(=\x22|:)\d/);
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

describe("Mistakes", () => {
  it("names how many benign requests one counted mistake refused and lists each request on its own row", () => {
    const [made] = mistakeLines([{ kinds: ["benign_refused", "customer_denied"], engine: "waf", test: 627, at: "2026-12-01T15:47:00Z",
      cases: [{ case: "board-normal-search", title: "작은따옴표가 들어간 일반 검색" }, { case: "board-normal-list", title: "글 목록" }], addresses: ["175.192.0.11"] }]);
    expect(made?.line).toContain(t("mistakes.benign_refused.waf", { count: 2 }));
    expect(made?.line).toContain("175.192.0.11");
    expect(made?.requests).toEqual(["작은따옴표가 들어간 일반 검색", "글 목록"]);
  });
});

describe("rule versions while the round is preparing", () => {
  it("shows the starting rules with no time until the server settles the round's start (review r39 2.4)", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      const reply = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
      if (url.includes("/events/")) return reply({ events: [], next: 0 });
      if (url.endsWith("/waf/versions/")) return reply([{ version: 1, applied_at: null, tested: null, same_as_tested: false, sha: "sha1", source: "setup" }]);
      return reply([]);
    }));
    render(<RuleVersions round={62} side="defence" placement="aside" />);
    await screen.findByText(t("versions.line", { engine: tFor("engine", "waf"), version: 1 }));
    expect(document.querySelector(".row-line-time")?.textContent).toBe("");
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

  it("shrinks every address label by the one scale the tightest needs", () => {
    expect(sharedScale([{ width: 100, free: 80 }, { width: 0, free: 10 }, { width: 50, free: 45 }])).toBe(0.8);
    expect(sharedScale([{ width: 0, free: 10 }])).toBe(1);
  });
});

