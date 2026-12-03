import { cleanup, fireEvent, render, screen } from "@testing-library/preact";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { t } from "../strings";
import { useDockTitle } from "./dockTitle";
import { AsideDock, floatEdges, insideBox } from "./AsideDock";
import { clampedPlace, dockKey, openedPlace, readDock } from "./asideDock";

const ids = ["objectives", "brief", "applied"];
const body = (id: string) => <p>{`body of ${id}`}</p>;
const objectives = t("pane.objectives");
const COLUMN = { left: 1026, right: 1366, top: 110, bottom: 768 };

function shown() {
  return render(<AsideDock side="defence" ids={ids} render={body} />);
}

function stored() {
  return JSON.parse(localStorage.getItem(dockKey("defence")) ?? "null");
}

function handleOf(name: string): HTMLElement {
  return screen.getByRole("button", { name: t("aside.collapse", { name }) });
}

function placeColumn() {
  const real = HTMLElement.prototype.getBoundingClientRect;
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
    if (this.tagName === "ASIDE") return { ...COLUMN, width: COLUMN.right - COLUMN.left, height: COLUMN.bottom - COLUMN.top, x: COLUMN.left, y: COLUMN.top } as DOMRect;
    if (this.classList.contains("dock-card")) return { left: 1040, top: 130, right: 1350, bottom: 300, width: 310, height: 170, x: 1040, y: 130 } as DOMRect;
    return real.call(this);
  });
}

function drag(handle: HTMLElement, from: { x: number; y: number }, to: { x: number; y: number }) {
  fireEvent.pointerDown(handle, { button: 0, pointerId: 1, clientX: from.x, clientY: from.y });
  fireEvent.pointerMove(handle, { pointerId: 1, clientX: to.x, clientY: to.y });
  fireEvent.pointerUp(handle, { pointerId: 1, clientX: to.x, clientY: to.y });
}

beforeEach(() => {
  localStorage.clear();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("aside dock", () => {
  it("folds a card by clicking its header and opens it again, with no fold or float buttons", () => {
    const view = shown();
    const handle = handleOf(objectives);
    expect(handle.getAttribute("aria-expanded")).toBe("true");
    expect(view.container.querySelectorAll(".dock-card button").length).toBe(0);
    fireEvent.pointerDown(handle, { button: 0, pointerId: 1, clientX: 5, clientY: 5 });
    fireEvent.pointerUp(handle, { pointerId: 1, clientX: 6, clientY: 5 });
    expect(screen.getByText("body of objectives").closest(".dock-body")?.hasAttribute("hidden")).toBe(true);
    expect(stored().cards.objectives.collapsed).toBe(true);
    expect(screen.getByText(objectives).closest(".card-head")).not.toBeNull();
    fireEvent.keyDown(screen.getByRole("button", { name: t("aside.expand", { name: objectives }) }), { key: "Enter" });
    expect(screen.getByText("body of objectives").closest(".dock-body")?.hasAttribute("hidden")).toBe(false);
  });

  it("undocks a card dragged out of the column and docks it again when dropped over the column, showing the drop place meanwhile", () => {
    placeColumn();
    const view = shown();
    const handle = handleOf(objectives);
    fireEvent.pointerDown(handle, { button: 0, pointerId: 1, clientX: 1100, clientY: 140 });
    fireEvent.pointerMove(handle, { pointerId: 1, clientX: 1110, clientY: 150 });
    expect(view.container.querySelector("aside.is-drop-target")).not.toBeNull();
    fireEvent.pointerMove(handle, { pointerId: 1, clientX: 500, clientY: 300 });
    expect(view.container.querySelector("aside.is-drop-target")).toBeNull();
    fireEvent.pointerUp(handle, { pointerId: 1, clientX: 500, clientY: 300 });
    const card = view.container.querySelector(".dock-floats .dock-card") as HTMLElement;
    expect(card.textContent).toContain("body of objectives");
    expect(stored().cards.objectives).toMatchObject({ floating: true, x: 440, y: 290 });
    expect(card.style.left).toBe("440px");
    drag(card.querySelector(".dock-handle") as HTMLElement, { x: 460, y: 300 }, { x: 1200, y: 400 });
    expect(view.container.querySelector(".dock-floats")).toBeNull();
    expect(view.container.querySelector("aside")?.textContent).toContain("body of objectives");
    expect(stored().cards.objectives.floating).toBeUndefined();
  });

  it("lets the column go when every card floats, and shows it as a drop place while one is dragged", () => {
    placeColumn();
    localStorage.setItem(dockKey("defence"), JSON.stringify({ hidden: false, cards: { objectives: { floating: true, x: 40, y: 50 }, brief: { floating: true, x: 40, y: 300 }, applied: { floating: true, x: 400, y: 50 } } }));
    const view = shown();
    expect(view.container.querySelector("aside")).toBeNull();
    const handle = view.container.querySelector(".dock-floats .dock-handle") as HTMLElement;
    fireEvent.pointerDown(handle, { button: 0, pointerId: 1, clientX: 60, clientY: 60 });
    fireEvent.pointerMove(handle, { pointerId: 1, clientX: 200, clientY: 200 });
    expect(view.container.querySelector("aside.aside-drop")).not.toBeNull();
    fireEvent.pointerMove(handle, { pointerId: 1, clientX: 1200, clientY: 300 });
    fireEvent.pointerUp(handle, { pointerId: 1, clientX: 1200, clientY: 300 });
    expect(view.container.querySelector("aside")?.textContent).toContain("body of objectives");
  });

  it("opens an old floating card with no position over the right column, clear of the main pane", () => {
    const column = document.createElement("aside");
    column.className = "aside";
    const main = document.createElement("main");
    main.className = "console-main";
    document.body.append(column, main);
    vi.spyOn(column, "getBoundingClientRect").mockReturnValue({ left: 1026, right: 1366 } as DOMRect);
    vi.spyOn(main, "getBoundingClientRect").mockReturnValue({ left: 68, right: 1026 } as DOMRect);
    expect(floatEdges(1366)).toEqual({ left: 1026, right: 1366 });
    expect(openedPlace(floatEdges(1366), 0, 320).x).toBeGreaterThanOrEqual(1026);
    column.remove();
    main.remove();
    expect(openedPlace({ left: 68, right: 1026 }, 1, 320)).toEqual({ x: 354, bottom: 16 });
  });

  it("names a card with the title and summary its pane gives, once, in its one header row", () => {
    function Titled() {
      useDockTitle(t("pane.objectives"), "1/3");
      return <p>body</p>;
    }
    localStorage.setItem(dockKey("defence"), JSON.stringify({ hidden: false, cards: { objectives: { floating: true, x: 40, y: 50 } } }));
    const view = render(<AsideDock side="defence" ids={["objectives"]} render={() => <Titled />} />);
    const card = view.container.querySelector(".dock-floats .dock-card") as HTMLElement;
    expect(card.querySelectorAll(".card-head").length).toBe(1);
    expect(screen.getAllByText(t("pane.objectives")).length).toBe(1);
    expect(card.querySelector(".card-head")?.textContent).toContain("1/3");
  });

  it("starts with the brief folded", () => {
    shown();
    expect(screen.getByText("body of brief").closest(".dock-body")?.hasAttribute("hidden")).toBe(true);
    expect(screen.getByText("body of objectives").closest(".dock-body")?.hasAttribute("hidden")).toBe(false);
  });

  it("keeps a dragged note inside the window and tells a point inside a box", () => {
    expect(clampedPlace(-50, -10, 320, 40, 1280, 800)).toEqual({ x: 0, y: 0 });
    expect(clampedPlace(5000, 5000, 320, 40, 1280, 800)).toEqual({ x: 960, y: 760 });
    expect(insideBox(COLUMN, 1100, 200)).toBe(true);
    expect(insideBox(COLUMN, 900, 200)).toBe(false);
    expect(insideBox(null, 1100, 200)).toBe(false);
  });

  it("restores folded and floating state from storage per side, and opens a column a stored hide left shut", () => {
    localStorage.setItem(dockKey("defence"), JSON.stringify({ hidden: true, cards: { brief: { collapsed: true }, objectives: { floating: true, x: 40, y: 50 } } }));
    const view = shown();
    const card = view.container.querySelector(".dock-floats .dock-card") as HTMLElement;
    expect(card.style.left).toBe("40px");
    expect(card.style.top).toBe("50px");
    expect(view.container.querySelector("aside")?.textContent).toContain("body of applied");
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
    fireEvent.keyDown(handleOf(objectives), { key: "Enter" });
    expect(screen.getByRole("button", { name: t("aside.expand", { name: objectives }) })).toBeTruthy();
  });

  it("ignores stored text that is not the dock state", () => {
    localStorage.setItem(dockKey("defence"), "not json");
    expect(readDock("defence")).toEqual({ hidden: false, cards: {} });
  });
});
