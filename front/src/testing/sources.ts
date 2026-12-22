import { readdirSync } from "node:fs";

export function sourceFiles(): string[] {
  return readdirSync("src", { recursive: true, encoding: "utf-8" })
    .filter((path) => /(?<!\.test|\.d)\.tsx?$/.test(path) && !path.startsWith("testing"))
    .map((path) => `src/${path}`);
}
