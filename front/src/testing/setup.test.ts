import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative, sep } from "node:path";
import { fireEvent, render, screen, waitFor } from "@testing-library/preact";
import { h } from "preact";
import { useEffect } from "preact/hooks";
import ts from "typescript";
import { describe, expect, it, vi } from "vitest";
import { announceSignedOut, CSRF_COOKIE, onSignedOut, renewCsrf } from "../api/client";
import { follow, forgetFollowing, HEARTBEAT_EVERY_MS, holdAllocation, settleRound } from "../api/follow";
import { readAhead } from "../api/hooks";
import { noteServerDate, serverOffsetMs } from "../api/serverClock";
import { notePressed, readAllocationAhead, readRoundAhead, shownStartingSeconds, startingFrom } from "../console/RoundHeader";
import { elapsedSince, forgetElapsed } from "../elapsed";
import { forgetRangeOpening, ProblemTiles } from "../pages/Home";
import { forgetSubmittedLoot, Loot } from "../panes/Loot";
import {
  rememberAllocation, rememberedAllocation, rememberedEndReason, rememberedMatchup, rememberedRound, rememberedScore, rememberEndReason,
  rememberMatchup, rememberRound, rememberRoundLine, rememberScore, roundGlimpse,
} from "../roundMemory";
import { navigate, useLeaveGuard } from "../router";
import { Turnstile, TURNSTILE_SCRIPT } from "../shell/Turnstile";
import { t } from "../strings";
import { rememberWargames, wargameName } from "../wargame";
import { FakeEventSource, sendToRound } from "./fakeEventSource";

const SRC = join(__dirname, "..");
const SETUP = readFileSync(join(__dirname, "setup.ts"), "utf-8");
const WRITING_METHODS = new Set(["add", "clear", "copyWithin", "delete", "fill", "pop", "push", "reverse", "set", "shift", "sort", "splice", "unshift"]);
const STEPPING = new Set([ts.SyntaxKind.PlusPlusToken, ts.SyntaxKind.MinusMinusToken]);

function sourceFiles(folder: string): string[] {
  return readdirSync(folder).flatMap((name) => {
    const path = join(folder, name);
    if (statSync(path).isDirectory()) return name === "testing" ? [] : sourceFiles(path);
    return /\.tsx?$/.test(name) && !/\.test\.tsx?$/.test(name) && !name.endsWith(".d.ts") ? [path] : [];
  });
}

function fromSrc(path: string): string {
  return relative(SRC, path).split(sep).join("/");
}

function parsed(text: string, file: string): ts.SourceFile {
  return ts.createSourceFile(file, text, ts.ScriptTarget.Latest, true, file.endsWith(".tsx") ? ts.ScriptKind.TSX : ts.ScriptKind.TS);
}

function unwrapped(node: ts.Expression): ts.Expression {
  let at = node;
  while (ts.isAsExpression(at) || ts.isSatisfiesExpression(at) || ts.isParenthesizedExpression(at) || ts.isTypeAssertionExpression(at) || ts.isNonNullExpression(at)) at = at.expression;
  return at;
}

function rootOf(node: ts.Expression): string | undefined {
  let at = unwrapped(node);
  while (ts.isPropertyAccessExpression(at) || ts.isElementAccessExpression(at)) at = unwrapped(at.expression);
  return ts.isIdentifier(at) ? at.text : undefined;
}

function writtenInto(node: ts.Node): string[] {
  const here: Array<string | undefined> = [];
  if (ts.isCallExpression(node) && ts.isPropertyAccessExpression(node.expression)) {
    const callee = node.expression;
    if (WRITING_METHODS.has(callee.name.text)) here.push(rootOf(callee.expression));
    if (callee.getText() === "Object.assign" && node.arguments[0]) here.push(rootOf(node.arguments[0]));
  }
  if (ts.isBinaryExpression(node) && node.operatorToken.kind >= ts.SyntaxKind.FirstAssignment && node.operatorToken.kind <= ts.SyntaxKind.LastAssignment) here.push(rootOf(node.left));
  if ((ts.isPrefixUnaryExpression(node) || ts.isPostfixUnaryExpression(node)) && STEPPING.has(node.operator)) here.push(rootOf(node.operand));
  if (ts.isDeleteExpression(node)) here.push(rootOf(node.expression));
  const below: string[] = [];
  ts.forEachChild(node, (child) => {
    below.push(...writtenInto(child));
  });
  return [...here.filter((name): name is string => name !== undefined), ...below];
}

function holdsNothingYet(value: ts.Expression): boolean {
  if (ts.isNewExpression(value)) {
    const given = value.arguments ?? [];
    return given.length === 0 || (given.length === 1 && holdsNothingYet(unwrapped(given[0]!)));
  }
  if (ts.isArrayLiteralExpression(value)) return value.elements.length === 0;
  if (ts.isObjectLiteralExpression(value)) return value.properties.length === 0;
  return false;
}

function namesBound(name: ts.BindingName): string[] {
  if (ts.isIdentifier(name)) return [name.text];
  return name.elements.flatMap((element) => (ts.isOmittedExpression(element) ? [] : namesBound(element.name)));
}

function keptAtModuleLevel(text: string, file: string): string[] {
  const source = parsed(text, file);
  const written = new Set(writtenInto(source));
  return source.statements.filter(ts.isVariableStatement).flatMap((statement) => {
    const constant = (statement.declarationList.flags & ts.NodeFlags.Const) !== 0;
    return statement.declarationList.declarations.flatMap((declaration) => {
      const names = namesBound(declaration.name);
      if (!constant) return names;
      const value = declaration.initializer && unwrapped(declaration.initializer);
      if (!value || !(ts.isNewExpression(value) || ts.isArrayLiteralExpression(value) || ts.isObjectLiteralExpression(value))) return [];
      return holdsNothingYet(value) ? names : names.filter((name) => written.has(name));
    });
  });
}

function resetBy(body: ts.Block): string[] {
  const reset: string[] = [];
  for (const statement of body.statements) {
    if (ts.isReturnStatement(statement) || ts.isThrowStatement(statement)) break;
    if (!ts.isExpressionStatement(statement)) continue;
    const said = unwrapped(statement.expression);
    if (ts.isCallExpression(said) && ts.isPropertyAccessExpression(said.expression)) {
      const target = unwrapped(said.expression.expression);
      const method = said.expression.name.text;
      const first = said.arguments[0];
      const emptied = method === "clear" || (method === "splice" && first !== undefined && ts.isNumericLiteral(first) && first.text === "0");
      if (emptied && ts.isIdentifier(target)) reset.push(target.text);
    }
    if (ts.isBinaryExpression(said) && said.operatorToken.kind === ts.SyntaxKind.EqualsToken) {
      const left = unwrapped(said.left);
      const target = ts.isPropertyAccessExpression(left) || ts.isElementAccessExpression(left) ? unwrapped(left.expression) : left;
      const given = unwrapped(said.right);
      const unchanged = ts.isIdentifier(left) && ts.isIdentifier(given) && given.text === left.text;
      if (ts.isIdentifier(target) && !unchanged) reset.push(target.text);
    }
  }
  return reset;
}

function forgetBodies(text: string, file: string, names: string[]): ts.Block[] {
  return parsed(text, file).statements.filter(ts.isFunctionDeclaration)
    .flatMap((declared) => (declared.name && names.includes(declared.name.text) && declared.body ? [declared.body] : []));
}

function forgottenBySetup(): Array<{ file: string; name: string }> {
  return [...SETUP.matchAll(/^import \{ ([^}]+) \} from "\.\.\/([^"]+)";$/gm)].flatMap((found) => {
    const file = ["ts", "tsx"].map((extension) => `${found[2]}.${extension}`).find((candidate) => existsSync(join(SRC, candidate))) ?? found[2]!;
    return found[1]!.split(",").map((name) => name.trim()).filter((name) => name.startsWith("forget")).map((name) => ({ file, name }));
  });
}

describe("the test setup", () => {
  it("forgets after every test what each module keeps at module level, so a file passes whatever ran before it in the same worker", () => {
    const keeping = new Map(sourceFiles(SRC).map((path) => [fromSrc(path), keptAtModuleLevel(readFileSync(path, "utf-8"), path)] as const)
      .filter(([, kept]) => kept.length > 0));
    const forgotten = forgottenBySetup();
    expect([...new Set(forgotten.map((one) => one.file))].sort()).toEqual([...keeping.keys()].sort());
    expect(forgotten.filter((one) => !SETUP.includes(`  ${one.name}();`)).map((one) => one.name)).toEqual([]);
    const leftOver = [...keeping].flatMap(([file, kept]) => {
      const names = forgotten.filter((one) => one.file === file).map((one) => one.name);
      const reset = new Set(forgetBodies(readFileSync(join(SRC, file), "utf-8"), file, names).flatMap(resetBy));
      return kept.filter((name) => !reset.has(name)).map((name) => `${file} ${name}`);
    });
    expect(leftOver).toEqual([]);
  });

  it("takes as kept a let or var, an empty Map, Set, array or object whatever its type, and a seeded one the module writes into", () => {
    const kept = (...lines: string[]) => keptAtModuleLevel(lines.join("\n"), "planted.ts");
    expect(kept("const handlers = new Map<string, (round: number) => void>();")).toEqual(["handlers"]);
    expect(kept("const seenSlots: number[] = [];")).toEqual(["seenSlots"]);
    expect(kept("const known = new Map<number, string>([]);")).toEqual(["known"]);
    expect(kept("const told = {};")).toEqual(["told"]);
    expect(kept("const seen = new Set<() => void>([() => undefined]);", "export function see(one: () => void) {", "  seen.add(one);", "}")).toEqual(["seen"]);
    expect(kept("const cache = { last: 0 };", "export function note(round: number) {", "  cache.last = round;", "}")).toEqual(["cache"]);
    expect(kept("const steps = [0];", "export function step() {", "  steps[0]++;", "}")).toEqual(["steps"]);
    expect(kept("let shown = \"\";", "var count = 0;")).toEqual(["shown", "count"]);
  });

  it("takes as constant a seeded Map, Set, array or object the module never writes into, and a formatter", () => {
    expect(keptAtModuleLevel([
      "const STOPPING = new Set([\"unknown_round\"]);",
      "const CSV_USERNAME = [\"username\", \"user_login\"];",
      "const FORFEIT_PATH = { attack: \"/api/a/\" } as const;",
      "const cache = { last: 0 };",
      "const DATE = new Intl.DateTimeFormat(\"ko-KR\");",
      "export function known(code: string) {",
      "  const local = new Set<string>();",
      "  local.add(code);",
      "  return STOPPING.has(code) || CSV_USERNAME.includes(code) || FORFEIT_PATH.attack === code || cache.last === 0 || DATE.format(0) === code;",
      "}",
    ].join("\n"), "planted.ts")).toEqual([]);
  });

  it("takes as forgotten only what a forget resets in its own top-level statements before any return", () => {
    const resets = (...lines: string[]) => forgetBodies(lines.join("\n"), "planted.ts", ["forgetAll"]).flatMap(resetBy);
    expect(resets("export function forgetAll(): void {", "  seen.clear();", "  shown = \"\";", "  cache.last = 0;", "  slots.splice(0);", "}"))
      .toEqual(["seen", "shown", "cache", "slots"]);
    expect(resets("export function forgetAll(): void {", "  return;", "  seen.clear();", "}")).toEqual([]);
    expect(resets("export function forgetAll(): void {", "  if (shown) seen.clear();", "  seen.delete(1);", "  slots.splice(1);", "  shown = shown;", "}")).toEqual([]);
  });
});

const MARKED_ROUND = 9901;
const MARKED_ALLOCATION = 9902;
const HELD_ALLOCATION = 9903;
const FOLLOWED_ROUND = 9904;
const SETTLED_ROUND = 9905;
const SHOWN_ROUND = 9906;
const KEPT_ROUND = 9907;
const ENDED_ROUND = 9908;
const MATCHED_ROUND = 9909;
const GLIMPSED_ROUND = 9910;
const KEPT_ALLOCATION = 9911;
const LOOTED_ROUND = 9912;
const SERVER_DATE = new Date(1_000_000_000).toUTCString();
let mounted = 0;
let signedOutHeard = 0;
let followedHeard = 0;
let streamsLeft: FakeEventSource[] = [];

function Marked() {
  useEffect(() => {
    mounted += 1;
    return () => {
      mounted -= 1;
    };
  }, []);
  return null;
}

function Guarded() {
  useLeaveGuard("leave", () => false);
  return null;
}

function heldFetch(asked: string[]) {
  return vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    asked.push(`${init?.method ?? "GET"} ${String(input)}`);
    return new Promise<Response>((_answer, refused) => {
      init?.signal?.addEventListener("abort", () => refused(new DOMException("aborted", "AbortError")));
    });
  });
}

function turnstileLoads(): Node[] {
  const appended: Node[] = [];
  const appending = vi.spyOn(document.head, "appendChild").mockImplementation((node) => {
    appended.push(node);
    return node;
  });
  render(h(Turnstile, { siteKey: "marked", onToken: () => undefined, resetOn: 0 }));
  appending.mockRestore();
  return appended;
}

function leaveMarks(mark: string): void {
  render(h(Marked, null));
  localStorage.setItem("mark", mark);
  sessionStorage.setItem("mark", mark);
  document.cookie = `mark=${mark}`;
  document.cookie = `pathed=${mark}; path=/`;
  navigate(`/marked/${mark}`);
  document.title = mark;
  document.body.append(document.createElement("aside"));
  new FakeEventSource(`/marked/${mark}`);
  vi.stubGlobal("marked", mark);
  vi.stubGlobal("fetch", heldFetch([]));
  holdAllocation(HELD_ALLOCATION);
  vi.useFakeTimers();
  readAhead("/api/wargames/", {});
  void readRoundAhead(MARKED_ROUND);
  void readAllocationAhead(MARKED_ALLOCATION);
  void renewCsrf();
  onSignedOut(() => {
    signedOutHeard += 1;
  });
  follow(FOLLOWED_ROUND, () => {
    followedHeard += 1;
  });
  streamsLeft = FakeEventSource.of(FOLLOWED_ROUND);
  settleRound(SETTLED_ROUND);
  turnstileLoads();
  window.turnstile = { render: () => mark, reset: () => undefined, remove: () => undefined };
  document.head.append(Object.assign(document.createElement("script"), { type: "text/plain", src: TURNSTILE_SCRIPT }));
  vi.spyOn(Math, "random").mockReturnValue(2);
  rememberWargames([{ id: "w9", name: mark }]);
  rememberScore(MARKED_ROUND, { objectives: [], free_actions: [], pending: false } as unknown as Parameters<typeof rememberScore>[1]);
  rememberRound({ round: KEPT_ROUND } as unknown as Parameters<typeof rememberRound>[0]);
  rememberEndReason(ENDED_ROUND, mark);
  rememberMatchup(MATCHED_ROUND, mark);
  rememberRoundLine({ round: GLIMPSED_ROUND } as unknown as Parameters<typeof rememberRoundLine>[0]);
  rememberAllocation({ allocation: KEPT_ALLOCATION } as unknown as Parameters<typeof rememberAllocation>[0]);
  noteServerDate(SERVER_DATE, 0, 0);
  notePressed(MARKED_ROUND);
  shownStartingSeconds(SHOWN_ROUND, new Date(0).toISOString(), 3_600_000);
  forgetElapsed("marked");
  elapsedSince("marked", 0);
}

function marksSeen() {
  return {
    mounted, storage: localStorage.length + sessionStorage.length, cookie: document.cookie, path: location.pathname,
    title: document.title, body: document.body.children.length, streams: FakeEventSource.opened.length,
    stubbed: "marked" in globalThis, spied: Math.random() === 2, fakeTimers: vi.isFakeTimers(), wargame: wargameName("w9"),
    score: rememberedScore(MARKED_ROUND) !== undefined, clock: serverOffsetMs(), pressed: startingFrom(MARKED_ROUND),
    elapsed: elapsedSince("marked", 1_000), streamsLeftOpen: streamsLeft.filter((stream) => !stream.closed).length,
    turnstile: "turnstile" in window, turnstileScripts: document.head.querySelectorAll(`script[src="${TURNSTILE_SCRIPT}"]`).length,
    remembered: [rememberedRound(KEPT_ROUND), rememberedEndReason(ENDED_ROUND), rememberedMatchup(MATCHED_ROUND), roundGlimpse(GLIMPSED_ROUND),
      rememberedAllocation(KEPT_ALLOCATION)].filter((kept) => kept !== undefined).length,
    shownStarting: shownStartingSeconds(SHOWN_ROUND, null, 0),
  };
}

function marksActedOn() {
  vi.useFakeTimers();
  const heardBefore = signedOutHeard;
  announceSignedOut();
  const asked: string[] = [];
  vi.stubGlobal("fetch", heldFetch(asked));
  readAhead("/api/wargames/", {});
  void readRoundAhead(MARKED_ROUND);
  void readAllocationAhead(MARKED_ALLOCATION);
  void renewCsrf();
  document.cookie = `${CSRF_COOKIE}=marked`;
  holdAllocation(HELD_ALLOCATION)();
  const unfollowSettled = follow(SETTLED_ROUND, () => undefined);
  const settledStreams = FakeEventSource.of(SETTLED_ROUND).length;
  unfollowSettled();
  const followedBefore = followedHeard;
  const unfollow = follow(FOLLOWED_ROUND, () => undefined);
  sendToRound(FOLLOWED_ROUND, { id: 1, kind: "player.joined" });
  unfollow();
  noteServerDate(SERVER_DATE, -10_000, 10_000);
  const clockAfterOneDate = serverOffsetMs();
  const turnstileScriptsAdded = turnstileLoads().length;
  const confirmed: string[] = [];
  vi.stubGlobal("confirm", (asking: string) => {
    confirmed.push(asking);
    return false;
  });
  const guarded = render(h(Guarded, null));
  history.pushState(null, "", "/went-back");
  window.dispatchEvent(new Event("popstate"));
  const wentBackTo = location.pathname;
  window.dispatchEvent(new Event("popstate"));
  guarded.unmount();
  return {
    signedOutHeard: signedOutHeard - heardBefore, asked: asked.sort(), settledStreams, followedHeardByAnEarlierTest: followedHeard - followedBefore,
    clockAfterOneDate, turnstileScriptsAdded, wentBackTo, confirmed: confirmed.length,
  };
}

function marksLeft() {
  return { ...marksSeen(), ...marksActedOn() };
}

const CLEAN = {
  mounted: 0, storage: 0, cookie: "", path: "/", title: "", body: 0, streams: 0, stubbed: false, spied: false,
  fakeTimers: false, wargame: "w9", score: false, clock: 0, pressed: null, elapsed: 0, streamsLeftOpen: 0,
  turnstile: false, turnstileScripts: 0, remembered: 0, shownStarting: 0, signedOutHeard: 0,
  asked: [
    `GET /api/allocations/${MARKED_ALLOCATION}/`, "GET /api/auth/csrf/", `GET /api/rounds/${MARKED_ROUND}/`, "GET /api/wargames/",
    `POST /api/allocations/${HELD_ALLOCATION}/heartbeat/`,
  ],
  settledStreams: 1, followedHeardByAnEarlierTest: 0, clockAfterOneDate: 1_000_000_500, turnstileScriptsAdded: 1, wentBackTo: "/", confirmed: 1,
};

describe("a test after one that left marks everywhere", () => {
  it("finds none of them and leaves its own (a)", () => {
    expect(marksLeft()).toEqual(CLEAN);
    leaveMarks("a");
  });

  it("finds none of them and leaves its own (b)", () => {
    expect(marksLeft()).toEqual(CLEAN);
    leaveMarks("b");
  });
});

describe("a forget that acts on what a test left running", () => {
  it("stops the heartbeat of an allocation a test left held", async () => {
    vi.useFakeTimers();
    const beats: string[] = [];
    document.cookie = `${CSRF_COOKIE}=held`;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      beats.push(String(input));
      return new Response(null, { status: 204 });
    }));
    holdAllocation(HELD_ALLOCATION);
    forgetFollowing();
    await vi.advanceTimersByTimeAsync(HEARTBEAT_EVERY_MS * 2);
    expect(beats).toEqual([`/api/allocations/${HELD_ALLOCATION}/heartbeat/`]);
  });

  it("ends a range opening a test left out on the home page: a new one can start before the old answer settles, and the old answer moves no address", async () => {
    const answers: Array<(answer: Response) => void> = [];
    document.cookie = `${CSRF_COOKIE}=opening`;
    vi.stubGlobal("fetch", vi.fn((_input: RequestInfo | URL, init?: RequestInit) => new Promise<Response>((answer, refused) => {
      answers.push(answer);
      init?.signal?.addEventListener("abort", () => refused(new DOMException("aborted", "AbortError")));
    })));
    const tiles = { wargames: [{ wargame: "w9", rounds: [] }] };
    const left = render(h(ProblemTiles, { catalogue: tiles }));
    fireEvent.click(screen.getByText(t("home.open_range")));
    left.unmount();
    forgetRangeOpening();
    const next = render(h(ProblemTiles, { catalogue: tiles }));
    fireEvent.click(screen.getByText(t("home.open_range")));
    next.unmount();
    expect(answers).toHaveLength(2);
    answers[0]!(new Response(JSON.stringify({ allocation: 7 }), { status: 201, headers: { "Content-Type": "application/json" } }));
    for (let turn = 0; turn < 20; turn += 1) await Promise.resolve();
    expect(location.pathname).toBe("/");
  });

  it("drops the loot a test submitted, so the next loot pane of that round shows no results", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const said = url.endsWith("/attack/loot/") && init?.method === "POST" ? { lost: false, matched: 0, objective: null }
        : url.endsWith("/attack/state/") ? { phase: "running", ends_at: null, end_reason: null, remaining: { left: 3, origin: null }, origins: [] }
          : { events: [], next: 0 };
      return new Response(JSON.stringify(said), { status: 200, headers: { "Content-Type": "application/json" } });
    }));
    document.cookie = `${CSRF_COOKIE}=looted`;
    const looted = render(h(Loot, { round: LOOTED_ROUND, side: "attack" }));
    const box = await screen.findByLabelText(t("pane.loot")) as HTMLTextAreaElement;
    await waitFor(() => expect(box.disabled).toBe(false));
    fireEvent.input(box, { target: { value: `{"admin": "h1"}` } });
    fireEvent.click(screen.getByText(t("loot.submit")));
    await waitFor(() => expect(screen.getByText(t("loot.results"))).toBeTruthy());
    looted.unmount();
    forgetSubmittedLoot();
    render(h(Loot, { round: LOOTED_ROUND, side: "attack" }));
    expect(screen.queryByText(t("loot.results"))).toBeNull();
  });
});
