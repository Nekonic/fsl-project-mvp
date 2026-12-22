import { readFileSync } from "node:fs";
import { expect, it } from "vitest";
import { sourceFiles } from "./sources";

it("each module that keeps a value of its own is emptied after every test, so that no test passes on what another left", () => {
  const keeping = sourceFiles()
    .filter((path) => /^(?:export )?(?:let |const \w+(?:: [^=]+)? = new (?:Weak)?(?:Map|Set)\b[^(]*\(\))/m.test(readFileSync(path, "utf-8")));
  const setup = readFileSync("src/testing/setup.ts", "utf-8");
  const emptied = [...setup.matchAll(/^import \{ (forget\w+) \} from "\.\.\/([^"]+)";$/gm)].filter(([, name]) => setup.includes(`  ${name}();`)).map(([, , path]) => `src/${path}`);
  expect(keeping.map((path) => path.replace(/\.tsx?$/, "")).sort()).toEqual(emptied.sort());
});
