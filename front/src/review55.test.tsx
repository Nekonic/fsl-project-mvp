import { cleanup } from "@testing-library/preact";
import { afterEach, describe, expect, it } from "vitest";
import { actionFacts, lootRefusedText, rowParts } from "./pages/Debrief";
import { addressList, mistakeLines } from "./panes/Mistakes";
import { t } from "./strings";

afterEach(() => {
  cleanup();
});

const CELLS = [t("r32.debrief.fact.requests"), t("r52.col.alerted_requests"), t("r32.debrief.fact.blocked"), t("r40.debrief.fact.denied")];

describe("every action row kind shows the same cells (review r55 N4)", () => {
  it("gives a free row and a site pane row 요청, 알림이 난 요청, 룰로 차단 and deny로 막힘", () => {
    const free = { lane: "attack", kind: "free_actions", at: null, origin: "5.188.10.10", count: 3, alerted_requests: 1, blocked: 0, denied: 2, limited: 0, actions: [] };
    const site = { ...free, via: "site" };
    for (const row of [free, site]) {
      expect(actionFacts(row as never).map(([label]) => label)).toEqual(expect.arrayContaining(CELLS));
      expect(rowParts(row as never).facts.map(([label]) => label)).toEqual(expect.arrayContaining(CELLS));
    }
    expect(rowParts(site as never).main).toBe(t("r35.debrief.site_requests"));
  });
});

describe("the debrief names a loot refusal as the console did (review r55 N7)", () => {
  it("says the table had no username and hash columns", () => {
    expect(lootRefusedText({ kind: "loot.refused", reason: "not_accounts" } as never)).toBe(t("debrief.row.loot.refused.not_accounts"));
  });
});

describe("a deny of many customers names a few and the count of the rest (review r55 N9)", () => {
  const eighty = Array.from({ length: 80 }, (_, at) => `10.20.${Math.floor(at / 250)}.${(at % 250) + 1}`);

  it("folds the addresses in the mistakes table", () => {
    const folded = t("r56.addresses.folded", { shown: eighty.slice(0, 3).join(", "), rest: "77" });
    expect(addressList(eighty)).toBe(folded);
    const [made] = mistakeLines([{ kinds: ["customer_denied"], engine: "waf", test: 1, at: "2026-12-05T00:00:00Z", cases: [], addresses: eighty }]);
    expect(made!.line).toContain(folded);
    expect(made!.line).not.toContain(eighty[3]!);
  });

  it("lists three or fewer addresses as they are", () => {
    expect(addressList(["10.0.0.1", "10.0.0.2"])).toBe("10.0.0.1, 10.0.0.2");
  });
});
