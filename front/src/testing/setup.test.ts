import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative, sep } from "node:path";
import { describe, expect, it } from "vitest";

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
