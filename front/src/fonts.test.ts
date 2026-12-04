import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

const FRONT = process.cwd();
const read = (path: string) => readFileSync(path, "utf-8");

function importedStyles(): string[] {
  return [...read(join(FRONT, "src/main.tsx")).matchAll(/^import "([^".][^"]*\.css)";$/gm)].map((match) => match[1] ?? "");
}

function declaredFamilies(): Set<string> {
  const families = importedStyles().flatMap((style) => [...read(join(FRONT, "node_modules", style)).matchAll(/font-family:\s*['"]([^'"]+)['"]/g)].map((match) => match[1] ?? ""));
  return new Set(families);
}

function firstFamily(token: string): string {
  const line = read(join(FRONT, "src/theme/tokens.css")).match(new RegExp(`${token}:\\s*['"]([^'"]+)['"]`));
  return line?.[1] ?? "";
}

describe("console fonts", () => {
  it("bundles the first family of each font token, so no page depends on a font installed on the viewer's PC (review r47 C5)", () => {
    const bundled = declaredFamilies();
    for (const token of ["--font-sans", "--font-mono"]) expect(bundled).toContain(firstFamily(token));
  });
});
