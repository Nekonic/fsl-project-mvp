import { describe, expect, it } from "vitest";
import { t, type StringKey } from "../strings";

const SENTENCES_OF_THE_ATTACKER_S_GOAL: StringKey[] = [
  "debrief.row.objective.lost", "error.objective_fallen", "loot.no_match",
];

describe("objective wording", () => {
  it("marks a taken objective 탈취됨 and heads its column 탈취, with nothing for one not taken", () => {
    expect(t("objective.lost")).toBe("탈취됨");
    expect(t("result.achieved")).toBe("탈취");
    expect(t("end_reason.all_objectives_lost")).toBe("목표 모두 탈취됨");
    expect(t("objective.lost_by_penalty")).toBe("방어 실패로 잃음");
  });

  it("keeps the sentences that tell of the attacker reaching an objective in 달성", () => {
    for (const key of SENTENCES_OF_THE_ATTACKER_S_GOAL) {
      expect(t(key)).not.toContain("탈취");
    }
  });
});
