import { readFileSync } from "node:fs";
import { expect, it } from "vitest";

const read = (path: string) => readFileSync(path, "utf-8");

it("the first font of the text and of the code is bundled, so no page depends on a font installed on the viewer's PC", () => {
  const styles = [...read("src/main.tsx").matchAll(/^import "([^".][^"]*\.css)";$/gm)].map((found) => read(`node_modules/${found[1]}`));
  const bundled = styles.flatMap((style) => [...style.matchAll(/font-family:\s*['"]([^'"]+)['"]/g)].map((found) => found[1]));
  const first = (token: string) => new RegExp(`${token}:\\s*['"]([^'"]+)['"]`).exec(read("src/theme/tokens.css"))?.[1];
  expect(bundled).toEqual(expect.arrayContaining([first("--font-sans"), first("--font-mono")]));
});

it("code is drawn without ligatures, so -> in a rule stays two characters", () => {
  const css = read("src/theme/components.css");
  expect(css).toMatch(/^html \{[^}]*font-variant-ligatures: none;/m);
  expect(css).not.toMatch(/font-variant-ligatures:\s*(normal|common|contextual|discretionary)|"(liga|calt)" 1/);
});
