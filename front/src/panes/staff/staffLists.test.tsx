import { describe, expect, it } from "vitest";
import { latestPerTitle, problemsOf } from "./ProblemList";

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

  it("lists one wargame's problems in the order they were made, without the ones tests left, except the one that is open", () => {
    const problems = [
      { id: 9, wargame: "w1", title: "Later", published: false }, { id: 4, wargame: "w1", title: "Earlier", published: true },
      { id: 5, wargame: "w1", title: "Acceptance match w1", published: false }, { id: 6, wargame: "w2", title: "Other", published: true },
    ];
    expect(problemsOf(problems, "w1", null).map((one) => one.id)).toEqual([4, 9]);
    expect(problemsOf(problems, "w1", 5).map((one) => one.id)).toEqual([4, 5, 9]);
  });
});
