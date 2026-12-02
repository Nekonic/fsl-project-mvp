import { cleanup, fireEvent, render, screen } from "@testing-library/preact";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { t } from "../strings";
import { AsideDock } from "./AsideDock";
import { clampedPlace, dockKey, openedPlace, readDock } from "./asideDock";

const ids = ["objectives", "brief"];
const body = (id: string) => <p>{`body of ${id}`}</p>;
const objectives = t("pane.objectives");

function shown() {
  return render(<AsideDock side="defence" ids={ids} render={body} />);
}

function stored() {
  return JSON.parse(localStorage.getItem(dockKey("defence")) ?? "null");
}

beforeEach(() => {
  localStorage.clear();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("aside dock", () => {
  it("collapses a card to its header and expands it again", () => {
    shown();
    const collapse = screen.getByRole("button", { name: t("aside.collapse", { name: objectives }) });
    expect(collapse.getAttribute("aria-expanded")).toBe("true");
    fireEvent.click(collapse);
    expect(screen.getByText("body of objectives").closest(".dock-body")?.hasAttribute("hidden")).toBe(true);
    expect(screen.getByText(objectives).closest(".dock-bar")).not.toBeNull();
    expect(stored().cards.objectives.collapsed).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: t("aside.expand", { name: objectives }) }));
    expect(screen.getByText("body of objectives").closest(".dock-body")?.hasAttribute("hidden")).toBe(false);
  });

  it("hides the whole column to a narrow tab and opens it again", () => {
    const view = shown();
    fireEvent.click(screen.getByRole("button", { name: t("aside.hide") }));
    expect(view.container.querySelector(".aside-tab")).not.toBeNull();
    expect(screen.queryByText("body of brief")).toBeNull();
    expect(stored().hidden).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: t("aside.show") }));
    expect(screen.getByText("body of brief")).toBeTruthy();
    expect(stored().hidden).toBe(false);
  });

  it("undocks a card over the main pane, moves it by its header and docks it back", () => {
    const view = shown();
    fireEvent.click(screen.getByRole("button", { name: t("aside.undock", { name: objectives }) }));
    const card = view.container.querySelector(".dock-floats .dock-card") as HTMLElement;
    expect(card.textContent).toContain("body of objectives");
    expect(view.container.querySelector("aside")?.textContent).not.toContain("body of objectives");
    const bar = card.querySelector(".dock-bar") as HTMLElement;
    fireEvent.pointerDown(bar, { button: 0, pointerId: 1, clientX: 10, clientY: 10 });
    fireEvent.pointerMove(bar, { pointerId: 1, clientX: 110, clientY: 60 });
    fireEvent.pointerUp(bar, { pointerId: 1, clientX: 110, clientY: 60 });
    expect(stored().cards.objectives.floating).toBe(true);
    expect(stored().cards.objectives).toMatchObject({ x: 100, y: 50 });
    expect(card.style.left).toBe("100px");
    fireEvent.click(screen.getByRole("button", { name: t("aside.dock", { name: objectives }) }));
    expect(view.container.querySelector(".dock-floats")).toBeNull();
    expect(view.container.querySelector("aside")?.textContent).toContain("body of objectives");
  });

  it("opens an undocked card at the bottom right of the main pane, clear of the right column and of other floated cards", () => {
    expect(openedPlace({ left: 68, right: 1026 }, 0, 320)).toEqual({ x: 690, bottom: 16 });
    expect(openedPlace({ left: 68, right: 1026 }, 1, 320)).toEqual({ x: 354, bottom: 16 });
    expect(openedPlace({ left: 68, right: 1026 }, 2, 320)).toEqual({ x: 690, bottom: 72 });
    const view = shown();
    fireEvent.click(screen.getByRole("button", { name: t("aside.undock", { name: objectives }) }));
    const card = view.container.querySelector(".dock-floats .dock-card") as HTMLElement;
    expect(card.style.bottom).toBe("16px");
    expect(card.style.top).toBe("");
    expect(stored().cards.objectives).toEqual({ floating: true });
  });

  it("keeps a dragged note inside the window", () => {
    expect(clampedPlace(-50, -10, 320, 40, 1280, 800)).toEqual({ x: 0, y: 0 });
    expect(clampedPlace(5000, 5000, 320, 40, 1280, 800)).toEqual({ x: 960, y: 760 });
  });

  it("restores collapsed, undocked and hidden state from storage per side", () => {
    localStorage.setItem(dockKey("defence"), JSON.stringify({ hidden: true, cards: { brief: { collapsed: true }, objectives: { floating: true, x: 40, y: 50 } } }));
    const view = shown();
    expect(view.container.querySelector(".aside-tab")).not.toBeNull();
    const card = view.container.querySelector(".dock-floats .dock-card") as HTMLElement;
    expect(card.style.left).toBe("40px");
    expect(card.style.top).toBe("50px");
    fireEvent.click(screen.getByRole("button", { name: t("aside.show") }));
    expect(screen.getByText("body of brief").closest(".dock-body")?.hasAttribute("hidden")).toBe(true);
    expect(readDock("attack")).toEqual({ hidden: false, cards: {} });
  });

  it("works when storage throws", () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    shown();
    fireEvent.click(screen.getByRole("button", { name: t("aside.collapse", { name: objectives }) }));
    expect(screen.getByRole("button", { name: t("aside.expand", { name: objectives }) })).toBeTruthy();
  });

  it("ignores stored text that is not the dock state", () => {
    localStorage.setItem(dockKey("defence"), "not json");
    expect(readDock("defence")).toEqual({ hidden: false, cards: {} });
  });

  it("offers no undock at phone width and keeps collapse", () => {
    vi.spyOn(globalThis, "matchMedia").mockImplementation((query: string) => ({
      matches: true, media: query, onchange: null,
      addEventListener: () => undefined, removeEventListener: () => undefined,
      addListener: () => undefined, removeListener: () => undefined, dispatchEvent: () => false,
    }) as MediaQueryList);
    localStorage.setItem(dockKey("defence"), JSON.stringify({ hidden: true, cards: { objectives: { floating: true, x: 1, y: 1 } } }));
    const view = shown();
    expect(screen.queryByRole("button", { name: t("aside.undock", { name: objectives }) })).toBeNull();
    expect(view.container.querySelector(".dock-floats")).toBeNull();
    expect(view.container.querySelector(".aside-tab")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: t("aside.collapse", { name: objectives }) }));
    expect(screen.getByText("body of objectives").closest(".dock-body")?.hasAttribute("hidden")).toBe(true);
  });
});
