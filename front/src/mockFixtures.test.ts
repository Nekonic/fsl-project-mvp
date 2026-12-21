import { readdirSync, readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

const UNCHECKED = [" as never", " as unknown", " as any"];

describe("mock fixtures", () => {
  it("answer with bodies checked against the committed API schema, with no cast that turns the check off", () => {
    const cast = readdirSync("mock/fixtures").filter((name) => name.endsWith(".ts"))
      .flatMap((name) => readFileSync(`mock/fixtures/${name}`, "utf-8").split("\n").map((line, index) => [name, index + 1, line] as const))
      .filter(([, , line]) => UNCHECKED.some((word) => line.includes(word)))
      .map(([name, line]) => `${name}:${line}`);
    expect(cast).toEqual([]);
  });
});
