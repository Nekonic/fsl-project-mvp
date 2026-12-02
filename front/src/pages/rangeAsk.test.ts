import { afterEach, describe, expect, it } from "vitest";
import { to } from "../links";
import { rangeAskKey, rangeAskOf, rememberRangeAsk } from "./rangeAsk";

afterEach(() => {
  localStorage.clear();
});

describe("range return link", () => {
  it("goes back to the range with the problem it was opened for, so the lobby does not fall back to 1:1", () => {
    rememberRangeAsk(67, { problem: 17 });
    expect(to.allocation(67, rangeAskOf(67))).toBe("/allocations/67?problem=17");
  });

  it("keeps a range opened without a problem as a plain link, and reads nothing from a broken entry", () => {
    rememberRangeAsk(68, {});
    expect(to.allocation(68, rangeAskOf(68))).toBe("/allocations/68");
    localStorage.setItem(rangeAskKey(69), "{not json");
    expect(rangeAskOf(69)).toEqual({});
  });
});
