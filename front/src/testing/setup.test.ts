import { readdirSync, readFileSync } from "node:fs";
import { expect, it } from "vitest";

it("each module that keeps a value of its own is emptied after every test, so that no test passes on what another left", () => {
  const keeping = readdirSync("src", { recursive: true, encoding: "utf-8" })
    .filter((path) => /(?<!\.test|\.d)\.tsx?$/.test(path) && !path.startsWith("testing"))
    .filter((path) => /^(?:export )?(?:let |const \w+(?:: [^=]+)? = new (?:Weak)?(?:Map|Set)\b[^(]*\(\))/m.test(readFileSync(`src/${path}`, "utf-8")));
  const setup = readFileSync("src/testing/setup.ts", "utf-8");
  const emptied = [...setup.matchAll(/^import \{ (forget\w+) \} from "\.\.\/([^"]+)";$/gm)].filter(([, name]) => setup.includes(`  ${name}();`)).map(([, , path]) => path);
  expect(keeping.map((path) => path.replace(/\.tsx?$/, "")).sort()).toEqual(emptied.sort());
});
