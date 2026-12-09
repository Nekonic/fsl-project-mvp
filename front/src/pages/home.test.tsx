import { readFileSync } from "node:fs";
import { join } from "node:path";
import { cleanup, fireEvent, render, screen } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { forgetServerClock } from "../api/serverClock";
import { minutesSeconds } from "../format";
import { forgetRounds } from "../roundMemory";
import { t } from "../strings";
import { Tile } from "../ui";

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


describe("the home tiles", () => {
  it("lifts only a home tile that opens a range on click", () => {
    const css = readFileSync(join(__dirname, "../theme/components.css"), "utf8");
    expect(css).not.toMatch(/\.tile:hover/);
    expect(css).toMatch(/\.tile-opens:hover/);
  });

  it("opens the range when the tile itself is clicked, not only its button", () => {
    const opened = vi.fn();
    render(<Tile icon="flag" title="Tile" onOpen={opened} action={<button type="button">go</button>} />);
    fireEvent.click(document.querySelector(".tile-title")!);
    expect(opened).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByText("go"));
    expect(opened).toHaveBeenCalledTimes(1);
  });
});

describe("a range being built", () => {
  it("shows the time since the press as minutes and seconds", () => {
    expect(t("lobby.preparing_elapsed", { elapsed: minutesSeconds(192) })).toBe("준비 중 03:12");
  });
});
