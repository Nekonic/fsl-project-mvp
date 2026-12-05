import { cleanup, render, screen } from "@testing-library/preact";
import { afterEach, describe, expect, it } from "vitest";
import { score } from "../../mock/fixtures/result";
import { t } from "../strings";
import { MistakesLine } from "./Mistakes";
import { ScoreReport } from "./Score";

afterEach(() => cleanup());

const MISTAKES_ALLOWED = 3;

const made = (at: string, address: string) => ({ kinds: ["customer_denied" as const], engine: "waf" as const, test: 1, at, cases: [], addresses: [address] });
const three = [made("2026-12-02T18:50:00Z", "73.0.0.11"), made("2026-12-02T18:51:00Z", "73.0.0.12"), made("2026-12-02T18:52:00Z", "175.192.0.11")];

describe("the chances-left banner", () => {
  it("shows only the chances left, with no fold, no detail and no rule lines", () => {
    const view = render(<MistakesLine mistakes={{ counted: true, allowed: MISTAKES_ALLOWED, left: 0, made: three }} />);
    expect(view.container.textContent).toBe(t("mistakes.left", { left: 0, allowed: MISTAKES_ALLOWED }));
    expect(view.container.querySelector("details, button, [title]")).toBeNull();
  });
});

describe("the result of a round the defender lost by mistakes", () => {
  it("lists the three mistakes that ended it", () => {
    render(<ScoreReport score={{ ...score, mistakes: three, mistakes_allowed: MISTAKES_ALLOWED }} />);
    expect(screen.getByText(t("result.mistakes_title"))).toBeTruthy();
    expect(screen.getByText(t("result.mistakes_ended", { allowed: MISTAKES_ALLOWED }))).toBeTruthy();
    const said = document.body.textContent ?? "";
    for (const address of ["73.0.0.11", "73.0.0.12", "175.192.0.11"]) expect(said).toContain(address);
  });

  it("lists each mistake without a note on why it was counted, and restates no penalty rule, with no note on what its dash means", () => {
    const same = (at: string, test: number) => ({ kinds: ["benign_refused" as const], engine: "waf" as const, test, at, cases: [{ case: "board-normal-search", title: "Normal search" }], addresses: [] });
    const lost = score.objectives.lost.map((objective) => ({ ...objective, penalty: true, detected: false, responded: false }));
    render(<ScoreReport score={{ ...score, pending: false, objectives: { ...score.objectives, lost }, mistakes: [same("2026-12-02T18:50:00Z", 701), same("2026-12-02T18:51:00Z", 702), same("2026-12-02T18:52:00Z", 703)], mistakes_allowed: MISTAKES_ALLOWED }} />);
    const said = document.body.textContent ?? "";
    expect(said).not.toContain("따로 셌습니다");
    expect(said).not.toContain("모두 잃은 것으로 셉니다");
    expect(said).not.toContain("—로 표시");
  });

  it("shows no mistake section when there were none", () => {
    render(<ScoreReport score={score} />);
    expect(screen.queryByText(t("result.mistakes_title"))).toBeNull();
  });
});
