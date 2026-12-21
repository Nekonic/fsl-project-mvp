import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative, sep } from "node:path";
import { render } from "@testing-library/preact";
import { h } from "preact";
import { useEffect } from "preact/hooks";
import { describe, expect, it, vi } from "vitest";
import { noteServerDate, serverOffsetMs } from "../api/serverClock";
import { notePressed, startingFrom } from "../console/RoundHeader";
import { elapsedSince, forgetElapsed } from "../elapsed";
import { rememberedScore, rememberScore } from "../roundMemory";
import { rememberWargames, wargameName } from "../wargame";
import { FakeEventSource } from "./fakeEventSource";

const SRC = join(__dirname, "..");
const SETUP = readFileSync(join(__dirname, "setup.ts"), "utf-8");
const KEPT_AT_MODULE_LEVEL = [
  /^(?:export )?let [A-Za-z_$][\w$]*/m,
  /^(?:export )?const [A-Za-z_$][\w$]*(?:\s*:[^=]+)?\s*=\s*new (?:Map|Set|WeakMap|WeakSet)\b[^(]*\(\)/m,
];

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

function forgottenBySetup(): Array<{ file: string; name: string }> {
  return [...SETUP.matchAll(/^import \{ ([^}]+) \} from "\.\.\/([^"]+)";$/gm)].flatMap((found) => {
    const file = ["ts", "tsx"].map((extension) => `${found[2]}.${extension}`).find((candidate) => existsSync(join(SRC, candidate))) ?? found[2]!;
    return found[1]!.split(",").map((name) => name.trim()).filter((name) => name.startsWith("forget")).map((name) => ({ file, name }));
  });
}

describe("the test setup", () => {
  it("forgets after every test what each module keeps at module level, so a file passes whatever ran before it in the same worker", () => {
    const keeping = sourceFiles(SRC)
      .filter((path) => KEPT_AT_MODULE_LEVEL.some((pattern) => pattern.test(readFileSync(path, "utf-8"))))
      .map(fromSrc)
      .sort();
    const forgotten = forgottenBySetup();
    expect([...new Set(forgotten.map((one) => one.file))].sort()).toEqual(keeping);
    expect(forgotten.filter((one) => !SETUP.includes(`  ${one.name}();`)).map((one) => one.name)).toEqual([]);
  });
});

const MARKED_ROUND = 9901;
let mounted = 0;

function Marked() {
  useEffect(() => {
    mounted += 1;
    return () => {
      mounted -= 1;
    };
  }, []);
  return null;
}

function leaveMarks(mark: string): void {
  render(h(Marked, null));
  localStorage.setItem("mark", mark);
  sessionStorage.setItem("mark", mark);
  document.cookie = `mark=${mark}`;
  history.replaceState(null, "", `/marked/${mark}`);
  document.title = mark;
  document.body.append(document.createElement("aside"));
  new FakeEventSource(`/marked/${mark}`);
  vi.stubGlobal("marked", mark);
  vi.spyOn(Math, "random").mockReturnValue(2);
  vi.useFakeTimers();
  rememberWargames([{ id: "w9", name: mark }]);
  rememberScore(MARKED_ROUND, { objectives: [], free_actions: [], pending: false } as unknown as Parameters<typeof rememberScore>[1]);
  noteServerDate(new Date(Date.now() + 3_600_000).toUTCString(), Date.now(), Date.now());
  notePressed(MARKED_ROUND);
  forgetElapsed("marked");
  elapsedSince("marked", 0);
}

function marksLeft() {
  return {
    mounted, storage: localStorage.length + sessionStorage.length, cookie: document.cookie, path: location.pathname,
    title: document.title, body: document.body.children.length, streams: FakeEventSource.opened.length,
    stubbed: "marked" in globalThis, spied: Math.random() === 2, fakeTimers: vi.isFakeTimers(), wargame: wargameName("w9"),
    score: rememberedScore(MARKED_ROUND) !== undefined, clock: serverOffsetMs(), pressed: startingFrom(MARKED_ROUND),
    elapsed: elapsedSince("marked", 1_000),
  };
}

const CLEAN = {
  mounted: 0, storage: 0, cookie: "", path: "/", title: "", body: 0, streams: 0, stubbed: false, spied: false,
  fakeTimers: false, wargame: "w9", score: false, clock: 0, pressed: null, elapsed: 0,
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
