import { describe, expect, it } from "vitest";
import { botRunShown } from "./botRun";
import { clock, clockSeconds, day, ro } from "./format";
import { minutesUntil } from "./pages/RoundLobby";
import { t } from "./strings";

describe("what a person reads", () => {
  it("is Korea's time and day, whatever the browser's zone", () => {
    expect([clock("2026-11-28T15:42:17Z"), clockSeconds("2026-11-28T01:42:17Z"), day("2026-11-28T15:42:17Z")]).toEqual(["00:42", "10:42:17", "2026-11-29"]);
  });

  it("is a count with its thousands apart", () => {
    expect(t("home.held_range.ended", { count: 1111 })).toContain("1,111");
  });

  it.each([["정상 트래픽", "으로"], ["방어", "로"], ["서울", "로"], ["공격 Agent", "로"], ["w3", "으로"], ["w2", "로"]])("is %s with the particle %s", (word, particle) => {
    expect(ro(word)).toBe(particle);
  });

  it("is an Agent still queued as running once its round runs", () => {
    expect([botRunShown("queued", "running"), botRunShown("queued", "created"), botRunShown("finished", "running")]).toEqual(["running", "queued", "finished"]);
  });

  it("is the minutes a range is still kept, rounded up and never below zero", () => {
    const now = Date.parse("2026-12-03T10:00:00Z");
    expect(["2026-12-03T10:29:10Z", "2026-12-03T09:59:00Z"].map((at) => minutesUntil(at, now))).toEqual([30, 0]);
  });
});
