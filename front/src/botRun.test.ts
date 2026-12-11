import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";
import { botExitText } from "./botRun";
import { t } from "./strings";

const LAUNCHER_EXITS = ["success", "error_max_turns", "error_max_budget_usd", "error", "crashed", "timed_out", "round_ended"];
const PLATFORM_EXITS = ["launcher_restarted"];

function endReasonsInSchema(): string[] {
  const schema = readFileSync(join(process.cwd(), "..", "openapi", "schema.yaml"), "utf-8");
  const block = schema.split(/\n {4}EndedReasonEnum:\n/)[1];
  if (!block) throw new Error("openapi/schema.yaml has no EndedReasonEnum");
  const reasons: string[] = [];
  for (const line of block.split("\n").slice(1)) {
    const item = /^ {6}- (\S+)$/.exec(line);
    if (!item) break;
    reasons.push(item[1] as string);
  }
  return reasons;
}

describe("bot exit in the debrief", () => {
  it("names in Korean every exit the bot launcher and the platform write", () => {
    const reasons = endReasonsInSchema();
    expect(reasons).toContain("time_limit");
    const shown = [...LAUNCHER_EXITS, ...PLATFORM_EXITS, ...reasons].map((exit) => [exit, botExitText(exit)]);
    expect(shown.filter(([, text]) => !/[가-힣]/.test(text as string))).toEqual([]);
    expect(botExitText("error")).not.toBe(botExitText("crashed"));
  });

  it("names an exit it does not know as an abnormal end, never by its code", () => {
    expect(botExitText("error_max_structured_output_retries")).toBe(t("bot_exit.crashed"));
  });
});
