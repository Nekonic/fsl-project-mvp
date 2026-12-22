import { cleanup } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { forgetServerClock } from "../../api/serverClock";
import { latestPerTitle, leftByTests } from "./ProblemList";
import { forgetRounds } from "../../roundMemory";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
  forgetRounds();
  forgetServerClock();
  try {
    localStorage.clear();
  } catch {
    return;
  }
  history.replaceState(null, "", "/");
});

describe("the staff problem list", () => {
  it("lists one problem per title: the published ones and the latest draft, never older drafts", () => {
    const problems = [
      { id: 38, wargame: "w1", title: "Defend", published: false }, { id: 43, wargame: "w1", title: "Defend", published: false },
      { id: 20, wargame: "w2", title: "Plugin", published: true }, { id: 34, wargame: "w2", title: "Plugin", published: false }, { id: 36, wargame: "w2", title: "Plugin", published: false },
      { id: 16, wargame: "w1", title: "Other", published: true },
    ];
    expect(latestPerTitle(problems, null).map((one) => one.id)).toEqual([43, 20, 36, 16]);
    expect(latestPerTitle(problems, 34).map((one) => one.id)).toEqual([43, 20, 34, 36, 16]);
  });

  it("sets apart the problems the acceptance driver and the reviews leave behind", () => {
    expect(leftByTests("Acceptance pvp w1")).toBe(true);
    expect(leftByTests("게이트2 r10 새 문제 주소 점검")).toBe(true);
    expect(leftByTests("r15 URL 점검")).toBe(true);
    expect(leftByTests("커뮤니티 게시판 방어: Django SQL 인젝션 공격 대응")).toBe(false);
  });
});
