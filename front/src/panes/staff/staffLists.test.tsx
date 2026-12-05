import { cleanup, render, waitFor } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { forgetServerClock } from "../../api/serverClock";
import { latestPerTitle } from "./ProblemList";
import { forgetRounds } from "../../roundMemory";
import { t } from "../../strings";
import { Postures } from "../../pages/staff/Postures";
import { PostureList } from "./PostureList";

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

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

async function settle(): Promise<void> {
  for (let turn = 0; turn < 30; turn += 1) await Promise.resolve();
}

describe("the staff problem list", () => {
  it("lists one problem per title: the published ones and the latest draft, never older drafts", () => {
    const problems = [
      { id: 38, wargame: "board", title: "Defend", published: false }, { id: 43, wargame: "board", title: "Defend", published: false },
      { id: 20, wargame: "corp", title: "Plugin", published: true }, { id: 34, wargame: "corp", title: "Plugin", published: false }, { id: 36, wargame: "corp", title: "Plugin", published: false },
      { id: 16, wargame: "board", title: "Other", published: true },
    ];
    expect(latestPerTitle(problems, null).map((one) => one.id)).toEqual([43, 20, 36, 16]);
    expect(latestPerTitle(problems, 34).map((one) => one.id)).toEqual([43, 20, 34, 36, 16]);
  });
});

describe("the staff posture list", () => {
  it("shows no title on the postures list, which the top menu and the breadcrumb already name", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => (String(input).includes("/events/") ? json({ events: [], next: 0 }) : json([]))));
    render(<Postures params={{}} />);
    await settle();
    const titles = [...document.querySelectorAll("h1, h2")].map((node) => node.textContent);
    expect(titles.filter((title) => title === t("page.staff.postures"))).toHaveLength(0);
  });

  it("shows an empty table without waiting for the wargame read when only test postures exist", async () => {
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/staff/wargames/")) return new Promise<Response>(() => undefined);
      return Promise.resolve(json([{ id: 2, wargame: "board", name: "posture for Acceptance board", waf_files: {} }]));
    }));
    const list = render(<PostureList hrefOf={(id) => `/staff/postures/?id=${id}`} />);
    await waitFor(() => expect(list.container.querySelector("thead")).not.toBeNull());
    expect(list.container.querySelectorAll("tbody tr")).toHaveLength(0);
    expect(list.container.textContent).not.toContain("posture for Acceptance board");
    expect(list.container.querySelector(".loading")).toBeNull();
  });
});
