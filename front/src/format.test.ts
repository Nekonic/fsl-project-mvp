import { describe, expect, it } from "vitest";
import { clock, clockSeconds, day } from "./format";
import { writtenBlocks } from "./ui";
import { minutesUntil } from "./pages/RoundLobby";

describe("shown times", () => {
  it("shows a UTC instant in Korea Standard Time whatever the browser's zone", () => {
    expect(clock("2026-11-28T15:42:17Z")).toBe("00:42");
    expect(clockSeconds("2026-11-28T01:42:17Z")).toBe("10:42:17");
    expect(day("2026-11-28T15:42:17Z")).toBe("2026-11-29");
  });
});

describe("problem text blocks", () => {
  it("reads headings, list items and paragraphs as the staff wrote them", () => {
    expect(writtenBlocks("첫 줄\n둘째 줄\n\n## 판정\n- 하나\n- 둘\n끝 문장\n**참고 자료**")).toEqual([
      { kind: "paragraph", text: "첫 줄\n둘째 줄" },
      { kind: "heading", text: "판정" },
      { kind: "list", items: ["하나", "둘"] },
      { kind: "paragraph", text: "끝 문장" },
      { kind: "heading", text: "참고 자료" },
    ]);
  });
});

describe("return deadline", () => {
  it("counts whole minutes up to the deadline and never below zero", () => {
    const now = Date.parse("2026-12-03T10:00:00Z");
    expect(minutesUntil("2026-12-03T10:29:10Z", now)).toBe(30);
    expect(minutesUntil("2026-12-03T09:59:00Z", now)).toBe(0);
  });
});
