import { act, fireEvent, render, screen, within } from "@testing-library/preact";
import { describe, expect, it, vi } from "vitest";
import { App, ME_AGAIN_AFTER_MS, SIGNED_IN_KEY } from "./App";
import { t } from "./strings";
import { FakeEventSource } from "./testing/fakeEventSource";
import { field, press, type } from "./testing/page";
import { bodiesOf, json, nothing, refusal, serve, type Answer } from "./testing/serve";

const LEARNER = { user: "learner", is_staff: false, must_change_password: false, approved: true, pending_accounts: null };

const LOGIN = "POST /api/auth/login/";

const served = (answers: Record<string, Answer> = {}) => serve({ "GET /api/me/": () => json(LEARNER), ...answers }, "", nothing);
const fill = (label: string, value: string) => type(field(document.body, label), value);

async function settle(): Promise<void> {
  for (let turn = 0; turn < 20; turn += 1) await new Promise((resolve) => setTimeout(resolve, 0));
}

async function open(address: string, signedInBefore = true) {
  if (signedInBefore) localStorage.setItem(SIGNED_IN_KEY, "1");
  history.replaceState(null, "", address);
  const shown = render(<App />);
  await settle();
  return shown;
}

describe("who may open a page", () => {
  it.each([
    ["/login", "/login", null],
    ["/signup", "/signup", null],
    ["/", "/", null],
    ["/records", "/login", "/records"],
    ["/rounds/483/defence#waf", "/login", "/rounds/483/defence#waf"],
  ])("takes a visitor who never signed in from %s to %s, without asking who they are", async (address, page, back) => {
    const { called } = served();
    await open(address, false);
    expect(location.pathname).toBe(page);
    expect(new URLSearchParams(location.search).get("next")).toBe(back);
    expect(called).not.toContain("GET /api/me/");
  });

  it.each(["/staff", "/staff/wargames", "/staff/wargames/w1?tab=problems&problem=1", "/staff/users", "/staff/range"])("sends a learner at %s home, where the menu names no staff page", async (address) => {
    served();
    await open(address);
    expect(location.pathname).toBe("/");
    expect(document.querySelector(".side-menu")).toBeNull();
    expect([...document.querySelectorAll(".topnav-links a, .topnav-links button")].map((link) => link.textContent))
      .toEqual([t("nav.records"), t("nav.password"), t("auth.sign_out")]);
  });

  it.each([
    ["keeps the sign-in of a browser whose server was down", 503, "/records"],
    ["forgets the sign-in of an account that was refused", 403, "/login"],
  ])("%s, at the next visit", async (_name, status, page) => {
    served({ "GET /api/me/": () => refusal(status, "refused") });
    const first = await open("/records");
    first.unmount();
    served();
    history.replaceState(null, "", "/records");
    render(<App />);
    await settle();
    expect(location.pathname).toBe(page);
  });
});

describe("the main page of a visitor", () => {
  const LISTS: Record<string, Answer> = {
    "GET /api/problems/": () => json([{ id: 3, wargame: "w1", title: "Problem 3" }, { id: 4, wargame: "w1", title: "Problem 4" }]),
    "GET /api/wargames/": () => json([{ id: "w1", name: "First wargame", lead: "Lead of w1", host: "w1.example" }]),
  };
  const topLinks = () => [...document.querySelectorAll(".topnav-links a, .topnav-links button")].map((link) => [link.textContent, link.getAttribute("href")]);

  it("shows the hero and the problems a learner with no rounds sees, and asks for nothing that needs a session", async () => {
    const { called } = served(LISTS);
    const signedIn = await open("/");
    const seen = signedIn.container.querySelector("main")!.innerHTML;
    signedIn.unmount();
    localStorage.clear();
    called.length = 0;
    FakeEventSource.opened = [];
    const visitor = await open("/", false);
    expect(visitor.container.querySelector("main")!.innerHTML).toBe(seen);
    expect([...document.querySelectorAll(".tile-title")].map((title) => title.textContent)).toEqual(["Problem 3", "Problem 3", "Problem 3", "Problem 4", "Problem 4", "Problem 4"]);
    expect(topLinks()).toEqual([[t("page.login"), "/login"], [t("page.signup"), "/signup"]]);
    expect([...called].sort()).toEqual(["GET /api/problems/", "GET /api/wargames/"]);
    expect(FakeEventSource.opened).toEqual([]);
  });

  it.each([
    ["the tile", () => screen.getAllByText("Problem 4")[0]!.closest(".tile")!],
    ["its button", () => within(screen.getAllByText("Problem 4")[0]!.closest<HTMLElement>(".tile")!).getByText(t("home.open_range"))],
  ])("asks to sign in on a click on %s, and comes back to that problem with no range opened", async (_name, target) => {
    const scrolled: Array<string | null | undefined> = [];
    vi.spyOn(HTMLElement.prototype, "scrollIntoView").mockImplementation(function scroll(this: HTMLElement) {
      scrolled.push(this.querySelector(".tile-title")?.textContent);
    });
    const { called } = served({ ...LISTS, [LOGIN]: () => json(LEARNER) });
    await open("/", false);
    fireEvent.click(target());
    await settle();
    expect(location.pathname + location.search).toBe("/login?next=%2F%3Fproblem%3D4");
    expect(scrolled).toEqual([]);
    fill(t("auth.username"), "learner");
    fill(t("auth.password"), "violet-harbour-1187");
    fireEvent.submit(document.querySelector("form")!);
    await vi.waitFor(() => expect(scrolled).toEqual(["Problem 4"]));
    expect(location.pathname + location.search).toBe("/?problem=4");
    expect(screen.getByText(t("auth.sign_out"))).toBeTruthy();
    expect(called.filter((call) => call.startsWith("POST"))).toEqual([LOGIN]);
  });

  it("takes the place of a learner's once their session is gone, and asks for nothing more", async () => {
    const { called } = served({ ...LISTS, "GET /api/rounds/": () => refusal(401, "not_signed_in") });
    await open("/");
    expect(location.pathname + location.search).toBe("/");
    expect(topLinks().map(([label]) => label)).toEqual([t("page.login"), t("page.signup")]);
    expect(screen.getAllByText("Problem 3")).toHaveLength(3);
    const asked = called.length;
    await settle();
    expect(called).toHaveLength(asked);
  });
});

describe("a page opened while the platform is away", () => {
  it.each([
    ["the gateway answers 502", () => new Response("<h1>502 Bad Gateway</h1>", { status: 502 })],
    ["the gateway answers 429", () => refusal(429, "too_many")],
    ["the request is lost", () => Promise.reject(new TypeError("network"))],
  ])("says so when %s, and opens by itself once the platform answers", async (_what, away) => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const passes = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });
    const { answers } = served({ "GET /api/me/": away });
    localStorage.setItem(SIGNED_IN_KEY, "1");
    history.replaceState(null, "", "/records");
    render(<App />);
    await passes(ME_AGAIN_AFTER_MS * 2 + 100);
    expect(location.pathname).toBe("/records");
    expect(screen.getByRole("alert").textContent).toBe(t("error.network"));
    answers["GET /api/me/"] = () => json(LEARNER);
    await passes(ME_AGAIN_AFTER_MS);
    expect(screen.queryByRole("alert")).toBeNull();
    expect(location.pathname).toBe("/records");
    expect(document.querySelector(".topnav-links")).toBeTruthy();
  });

  it("asks again for what it read ahead while the platform was away", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const passes = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });
    const down = () => new Response("<h1>502 Bad Gateway</h1>", { status: 502 });
    const { answers, called } = served({ "GET /api/me/": down, "GET /api/rounds/95/": down, "GET /api/rounds/95/score/": down });
    localStorage.setItem(SIGNED_IN_KEY, "1");
    history.replaceState(null, "", "/rounds/95/result");
    render(<App />);
    await passes(100);
    const asked = () => called.filter((one) => one === "GET /api/rounds/95/").length;
    const before = asked();
    answers["GET /api/me/"] = () => json(LEARNER);
    await passes(ME_AGAIN_AFTER_MS);
    expect(before).toBeGreaterThan(0);
    expect(asked()).toBeGreaterThan(before);
  });
});

describe("a session", () => {
  it("starts with one sign-in request, and the next visit to the sign-in page goes home", async () => {
    const shownTo = served({
      "GET /api/auth/csrf/": () => {
        document.cookie = "cr_csrf=token";
        return json({ ok: true });
      },
      [LOGIN]: () => json(LEARNER),
    });
    document.cookie = "cr_csrf=; expires=Thu, 01 Jan 1970 00:00:00 GMT";
    history.replaceState(null, "", "/login");
    const shown = render(<App />);
    await settle();
    fill(t("auth.username"), "learner");
    fill(t("auth.password"), "violet-harbour-1187");
    fireEvent.submit(shown.container.querySelector("form")!);
    await vi.waitFor(() => expect(location.pathname).toBe("/"));
    expect(shownTo.called.slice(0, 2)).toEqual(["GET /api/auth/csrf/", LOGIN]);
    expect(bodiesOf(shownTo, LOGIN)).toMatchObject([{ username: "learner", password: "violet-harbour-1187" }]);
    shown.unmount();
    history.replaceState(null, "", "/login");
    render(<App />);
    await settle();
    expect(location.pathname).toBe("/");
  });

  it("ends once at 로그아웃, on the sign-in page, and asks for nothing more", async () => {
    let signedIn = true;
    const { called } = served({
      "POST /api/auth/logout/": () => {
        signedIn = false;
        return json(undefined, 204);
      },
      "GET /api/wargames/": () => (signedIn ? json([]) : refusal(401, "not_signed_in")),
    });
    await open("/");
    fireEvent.click(screen.getByText(t("auth.sign_out")));
    await settle();
    expect(location.pathname + location.search).toBe("/login");
    expect(called.at(-1)).toBe("POST /api/auth/logout/");
  });

  it("goes to sign in once when any call says it is gone, and asks for nothing more", async () => {
    const { called } = served({ "GET /api/records/": () => refusal(401, "not_signed_in") });
    await open("/records");
    expect(location.pathname).toBe("/login");
    const asked = called.length;
    await settle();
    expect(called).toHaveLength(asked);
  });

  it("that is gone while a page holds unsaved text asks to sign in over that page, and the text is there to save again", async () => {
    let signedIn = true;
    const STAFF = { ...LEARNER, user: "admin", is_staff: true };
    const SAVE = "POST /api/staff/wargames/";
    const shownTo = served({
      "GET /api/me/": () => json(STAFF),
      [SAVE]: () => refusal(signedIn ? 409 : 401, signedIn ? "in_use" : "not_signed_in"),
      [LOGIN]: () => {
        signedIn = true;
        return json(STAFF);
      },
    });
    await open("/staff/wargames/new");
    fill(t("staff.wargame.name"), "Typed name");
    signedIn = false;
    press(document.body, t("staff.save"));
    await screen.findByLabelText(t("auth.username"));
    fill(t("auth.username"), "admin");
    fireEvent.submit(document.querySelector("form")!);
    await vi.waitFor(() => expect(screen.queryByLabelText(t("auth.username"))).toBeNull());
    expect(location.pathname).toBe("/staff/wargames/new");
    press(document.body, t("staff.save"));
    await vi.waitFor(() => expect(bodiesOf(shownTo, SAVE)).toMatchObject([{ wargame: { name: "Typed name" } }, { wargame: { name: "Typed name" } }]));
  });

  it("holds an account with a temporary password on the password form, and lets it go home after the change", async () => {
    let mustChange = true;
    const me = () => json({ ...LEARNER, must_change_password: mustChange });
    const shownTo = served({
      "GET /api/me/": me,
      "POST /api/auth/password/": () => {
        mustChange = false;
        return me();
      },
    });
    const shown = await open("/records");
    expect(location.pathname).toBe("/password");
    expect(screen.queryByText(t("nav.records"))).toBeNull();
    expect(screen.getByText(t("auth.sign_out"))).toBeTruthy();
    fill(t("password.temporary"), "temporary-one");
    fill(t("password.new"), "violet-harbour-1187");
    fireEvent.submit(shown.container.querySelector("form")!);
    await vi.waitFor(() => expect(screen.getByText(t("password.changed"))).toBeTruthy());
    expect(bodiesOf(shownTo, "POST /api/auth/password/")).toEqual([{ current_password: "temporary-one", new_password: "violet-harbour-1187" }]);
    expect(screen.getByText(t("nav.records"))).toBeTruthy();
    await vi.waitFor(() => expect(location.pathname).toBe("/"), { timeout: 4000 });
  });

  it("takes an account that signs in with a temporary password on to the problem it pressed", async () => {
    const changing = { ...LEARNER, must_change_password: true };
    served({ [LOGIN]: () => json(changing), "POST /api/auth/password/": () => json(LEARNER) });
    await open("/login?next=%2F%3Fproblem%3D4", false);
    fill(t("auth.username"), "learner");
    fill(t("auth.password"), "temporary-one");
    fireEvent.submit(document.querySelector("form")!);
    await screen.findByText(t("password.title"));
    fill(t("password.temporary"), "temporary-one");
    fill(t("password.new"), "violet-harbour-1187");
    fireEvent.submit(document.querySelector("form")!);
    await vi.waitFor(() => expect(location.pathname + location.search).toBe("/?problem=4"), { timeout: 4000 });
  });
});

describe("a result page opened by its address", () => {
  it("reads the round and its score once each, while it still asks who is signed in", async () => {
    let answerMe: (response: Response) => void = () => undefined;
    const { called } = served({
      "GET /api/me/": () => new Promise((resolve) => { answerMe = resolve; }),
      "GET /api/rounds/77/": () => refusal(404, "not_found"),
      "GET /api/rounds/77/score/": () => refusal(404, "not_found"),
    });
    await open("/rounds/77/result");
    expect(called).toEqual(expect.arrayContaining(["GET /api/me/", "GET /api/rounds/77/", "GET /api/rounds/77/score/"]));
    answerMe(json(LEARNER));
    await settle();
    expect(called.filter((call) => call === "GET /api/rounds/77/score/")).toHaveLength(1);
  });
});
