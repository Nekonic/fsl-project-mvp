import { cleanup, fireEvent, render, screen } from "@testing-library/preact";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { t } from "../strings";
import { useDockTitle } from "./dockTitle";
import { AsideDock, floatEdges } from "./AsideDock";
import { clampedPlace, dockKey, openedPlace, readDock } from "./asideDock";

const ids = ["objectives", "brief", "applied"];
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
    expect(screen.getByText(objectives).closest(".card-head")).not.toBeNull();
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
    const bar = card.querySelector(".card-head") as HTMLElement;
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

  it("lays undocked cards out from the bottom right of the space they open over, clear of one another", () => {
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

  it("opens an undocked card over the right column while the column shows, so it covers none of the main pane's table", () => {
    const column = document.createElement("aside");
    column.className = "aside";
    const main = document.createElement("main");
    main.className = "console-main";
    document.body.append(column, main);
    vi.spyOn(column, "getBoundingClientRect").mockReturnValue({ left: 1026, right: 1366 } as DOMRect);
    vi.spyOn(main, "getBoundingClientRect").mockReturnValue({ left: 68, right: 1026 } as DOMRect);
    expect(floatEdges(1366)).toEqual({ left: 1026, right: 1366 });
    expect(openedPlace(floatEdges(1366), 0, 320).x).toBeGreaterThanOrEqual(1026);
    column.className = "aside aside-tab";
    expect(floatEdges(1366)).toEqual({ left: 68, right: 1026 });
    column.remove();
    main.remove();
  });

  it("names a folded or floating card with the title the card itself shows", () => {
    function Titled({ id }: { id: string }) {
      useDockTitle(id === "brief" ? t("pane.brief_pvp") : t("pane.objectives"));
      return <p>{`body of ${id}`}</p>;
    }
    render(<AsideDock side="defence" ids={ids} render={(id) => <Titled id={id} />} />);
    expect(screen.getByRole("button", { name: t("aside.expand", { name: t("pane.brief_pvp") }) })).toBeTruthy();
    expect(screen.getByText(t("pane.brief_pvp")).closest(".card-head")).not.toBeNull();
    expect(screen.queryByText(t("pane.brief"))).toBeNull();
  });

  it("shows a card's title once, in its one header row, docked, floating or folded", () => {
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
    fireEvent.click(screen.getByRole("button", { name: t("aside.collapse", { name: t("pane.objectives") }) }));
    expect(screen.getAllByText(t("pane.objectives")).filter((one) => one.closest(".card-head")).length).toBe(1);
  });

  it("puts the fold and pop-out controls as icon buttons with tooltips inside each card's header", () => {
    const view = shown();
    for (const head of view.container.querySelectorAll(".dock-card .card-head")) {
      const buttons = [...head.querySelectorAll("button")];
      expect(buttons.length).toBe(2);
      for (const button of buttons) {
        expect(button.querySelector("svg")).not.toBeNull();
        expect(button.textContent).toBe("");
        expect(button.getAttribute("title")).toBe(button.getAttribute("aria-label"));
      }
    }
    const hide = screen.getByRole("button", { name: t("aside.hide") });
    expect(hide.textContent).toBe("");
    expect(hide.getAttribute("title")).toBe(t("aside.hide"));
  });

  it("shrinks the column to a narrow strip when every card is folded or floated, and opens a card from it", () => {
    localStorage.setItem(dockKey("defence"), JSON.stringify({ hidden: false, cards: { brief: { collapsed: true }, applied: { collapsed: true }, objectives: { floating: true } } }));
    const view = shown();
    expect(view.container.querySelector("aside.aside-narrow")).not.toBeNull();
    fireEvent.click(screen.getByRole("button", { name: t("aside.expand", { name: t("pane.brief") }) }));
    expect(view.container.querySelector("aside.aside-narrow")).toBeNull();
    expect(screen.getByText("body of brief").closest(".dock-body")?.hasAttribute("hidden")).toBe(false);
  });

  it("starts with the brief folded", () => {
    shown();
    expect(screen.getByText("body of brief").closest(".dock-body")?.hasAttribute("hidden")).toBe(true);
    expect(screen.getByText("body of objectives").closest(".dock-body")?.hasAttribute("hidden")).toBe(false);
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

  it("offers undock at every width, with no phone-only layout", () => {
    vi.spyOn(globalThis, "matchMedia").mockImplementation((query: string) => ({
      matches: true, media: query, onchange: null,
      addEventListener: () => undefined, removeEventListener: () => undefined,
      addListener: () => undefined, removeListener: () => undefined, dispatchEvent: () => false,
    }) as MediaQueryList);
    shown();
    expect(screen.getByRole("button", { name: t("aside.undock", { name: objectives }) })).toBeTruthy();
  });
});
