import { existsSync, readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, it } from "vitest";
import server from "@strings/server.json";

const DIST = join(process.cwd(), "dist");

function bundled(folder: string): string {
  return readdirSync(folder, { withFileTypes: true })
    .map((entry) => (entry.isDirectory() ? bundled(join(folder, entry.name)) : /\.(js|css|html)$/.test(entry.name) ? readFileSync(join(folder, entry.name), "utf-8") : ""))
    .join("\n");
}

it.skipIf(!existsSync(DIST))("the bundle npm run build makes carries the console's strings and no key of the server's", () => {
  const text = bundled(DIST);
  expect(text).toContain("error.not_signed_in");
  expect(Object.keys(server).filter((key) => text.includes(key))).toEqual([]);
});
