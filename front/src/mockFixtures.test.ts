import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

const FIXTURES = join(process.cwd(), "mock", "fixtures");
const UNCHECKED = [" as never", " as unknown", " as any"];

describe("mock fixtures", () => {
  it("answer with bodies checked against the committed API schema, with no cast that turns the check off", () => {
    const cast = readdirSync(FIXTURES).filter((name) => name.endsWith(".ts"))
      .flatMap((name) => readFileSync(join(FIXTURES, name), "utf-8").split("\n").map((line, index) => [name, index + 1, line] as const))
      .filter(([, , line]) => UNCHECKED.some((word) => line.includes(word)))
      .map(([name, line]) => `${name}:${line}`);
    expect(cast).toEqual([]);
  });
});
