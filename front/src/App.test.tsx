import { cleanup, fireEvent, render, screen } from "@testing-library/preact";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App, SIGNED_IN_KEY } from "./App";
import { t } from "./strings";

interface Asked {
  url: string;
  method: string;
}

function json(status: number, body: unknown): Response {
  return new Response(status === 204 ? null : JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

const notSignedIn = () => json(401, { errors: [{ path: "", code: "not_signed_in" }] });

function server(signedIn: { value: boolean }, refuse: (url: string) => boolean = () => false) {
  const asked: Asked[] = [];
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    asked.push({ url, method });
    if (url === "/api/auth/logout/") {
      signedIn.value = false;
      return json(204, null);
    }
    if (!signedIn.value || refuse(url)) return notSignedIn();
    if (url === "/api/me/") return json(200, { user: "learner", is_staff: false, must_change_password: false, approved: true });
    return json(200, []);
  }));
  return asked;
}

async function settle(): Promise<void> {
  for (let turn = 0; turn < 20; turn += 1) await new Promise((resolve) => setTimeout(resolve, 0));
}

beforeEach(() => {
  localStorage.clear();
  document.cookie = "cr_csrf=token";
  history.replaceState(null, "", "/");
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("an anonymous visitor", () => {
  it("opens the sign-in and sign-up pages without asking who is signed in, so the browser logs no 401", async () => {
    const asked = server({ value: false });
    for (const page of ["/login", "/signup"]) {
      history.replaceState(null, "", page);
      const shown = render(<App />);
      await settle();
      shown.unmount();
    }
    expect(asked.filter((one) => one.url === "/api/me/")).toEqual([]);
  });

  it("sends a new visitor of a member page to sign in without asking who is signed in, so the browser logs no 401", async () => {
    const asked = server({ value: false });
    history.replaceState(null, "", "/records");
    render(<App />);
    await settle();
    expect(location.pathname).toBe("/login");
    expect(asked.filter((one) => one.url === "/api/me/")).toEqual([]);
  });

  it("still leaves the sign-in page for one who signed in on this browser before", async () => {
    server({ value: true });
    localStorage.setItem(SIGNED_IN_KEY, "1");
    render(<App />);
    await settle();
    cleanup();
    history.replaceState(null, "", "/login");
    render(<App />);
    await settle();
    expect(location.pathname).toBe("/");
  });
});

describe("the staff area", () => {
  async function opened(address: string, isStaff: boolean) {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/me/") return json(200, { user: "member", is_staff: isStaff, must_change_password: false, approved: true, opens: [] });
      return json(200, []);
    }));
    localStorage.setItem(SIGNED_IN_KEY, "1");
    history.replaceState(null, "", address);
    render(<App />);
    await settle();
  }

  it.each(["/staff", "/staff/wargames/w1?tab=problems&problem=1", "/staff/users", "/staff/range"])("sends a learner at %s to the main page, with no 관리자 in the top menu", async (address) => {
    await opened(address, false);
    expect(location.pathname).toBe("/");
    expect(document.querySelector(".side-menu")).toBeNull();
    expect([...document.querySelectorAll(".topnav-links a, .topnav-links button")].map((link) => link.textContent))
      .toEqual([t("nav.records"), t("nav.access"), t("nav.password"), t("auth.sign_out")]);
  });

  it("opens at 워게임 for staff, and keeps no old address of the 2 pages it replaced", async () => {
    await opened("/staff", true);
    expect(location.pathname).toBe("/staff");
    expect(document.querySelector(".side-menu [aria-current=page]")?.textContent).toBe("워게임");
    cleanup();
    for (const old of ["/staff/problems", "/staff/postures"]) {
      await opened(old, true);
      expect(document.querySelector(".side-menu")).toBeNull();
      cleanup();
    }
  });
});

describe("signing out", () => {
  it("ends the session, lands on the sign-in page once and asks for nothing more", async () => {
    const signedIn = { value: true };
    const asked = server(signedIn);
    localStorage.setItem(SIGNED_IN_KEY, "1");
    render(<App />);
    await settle();
    fireEvent.click(await screen.findByText(t("auth.sign_out")));
    await settle();
    expect(asked.filter((one) => one.url === "/api/auth/logout/" && one.method === "POST")).toHaveLength(1);
    expect(location.pathname).toBe("/login");
    expect(location.search).toBe("");
    expect(screen.getByRole("button", { name: t("auth.submit") })).toBeTruthy();
    const settled = asked.length;
    await settle();
    await new Promise((resolve) => setTimeout(resolve, 50));
    await settle();
    expect(asked.slice(settled)).toEqual([]);
    expect(asked.filter((one) => one.url.startsWith("/api/") && !["/api/me/", "/api/auth/logout/", "/api/auth/csrf/"].includes(one.url.split("?")[0]!)).length).toBeLessThanOrEqual(6);
  });

  it("keeps the pane of a console page in the address it sends a signed-out viewer back to", async () => {
    server({ value: false });
    history.replaceState(null, "", "/rounds/483/defence#waf");
    render(<App />);
    await settle();
    expect(location.pathname).toBe("/login");
    expect(new URLSearchParams(location.search).get("next")).toBe("/rounds/483/defence#waf");
  });

  it("sends the viewer to sign in once when any call says the session is gone", async () => {
    const signedIn = { value: true };
    const asked = server(signedIn, (url) => url.startsWith("/api/rounds/"));
    localStorage.setItem(SIGNED_IN_KEY, "1");
    render(<App />);
    await settle();
    await settle();
    expect(location.pathname).toBe("/login");
    const settled = asked.length;
    await new Promise((resolve) => setTimeout(resolve, 50));
    await settle();
    expect(asked.slice(settled)).toEqual([]);
    expect(asked.filter((one) => one.url === "/api/problems/").length).toBe(1);
  });
});

describe("signing in", () => {
  it("takes the account from the sign-in answer and fetches the CSRF cookie while the form is typed, so a submit is one request", async () => {
    document.cookie = "cr_csrf=; Max-Age=0";
    const asked: Asked[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      asked.push({ url, method: init?.method ?? "GET" });
      if (url === "/api/auth/csrf/") {
        document.cookie = "cr_csrf=token";
        return json(200, { ok: true });
      }
      if (url === "/api/auth/login/") return json(200, { user: "learner", is_staff: false, must_change_password: false, approved: true });
      if (url === "/api/me/") return notSignedIn();
      return json(200, []);
    }));
    history.replaceState(null, "", "/login");
    const shown = render(<App />);
    await settle();
    expect(asked.map((one) => one.url)).toEqual(["/api/auth/csrf/"]);
    fireEvent.input(screen.getByLabelText(t("auth.username")), { target: { value: "learner" } });
    fireEvent.input(screen.getByLabelText(t("auth.password")), { target: { value: "violet-harbour-1187" } });
    fireEvent.submit(shown.container.querySelector("form") as HTMLFormElement);
    await vi.waitFor(() => expect(location.pathname).toBe("/"));
    expect(asked.map((one) => one.url).slice(0, 2)).toEqual(["/api/auth/csrf/", "/api/auth/login/"]);
    expect(asked.filter((one) => one.url === "/api/me/")).toEqual([]);
  });
});

describe("an account that must change its password", () => {
  it("is sent to the password form from any page, can sign out there, is told the change took with the full menu like a normal change, and goes home", async () => {
    let mustChange = true;
    const asked: Asked[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      asked.push({ url, method: init?.method ?? "GET" });
      if (url === "/api/me/") return json(200, { user: "learner", is_staff: false, must_change_password: mustChange, approved: true });
      if (url === "/api/auth/password/") {
        mustChange = false;
        return json(200, { user: "learner", is_staff: false, must_change_password: false, approved: true });
      }
      if (mustChange) return json(403, { errors: [{ path: "", code: "password_change_required" }] });
      return json(200, []);
    }));
    localStorage.setItem(SIGNED_IN_KEY, "1");
    history.replaceState(null, "", "/records");
    const shown = render(<App />);
    await vi.waitFor(() => expect(location.pathname).toBe("/password"));
    await vi.waitFor(() => expect(screen.getByLabelText(t("password.temporary"))).toBeTruthy());
    expect(screen.getByText(t("auth.sign_out"))).toBeTruthy();
    fireEvent.input(screen.getByLabelText(t("password.temporary")), { target: { value: "temporary-one" } });
    fireEvent.input(screen.getByLabelText(t("password.new")), { target: { value: "violet-harbour-1187" } });
    fireEvent.submit(shown.container.querySelector("form") as HTMLFormElement);
    await vi.waitFor(() => expect(screen.getByText(t("password.changed"))).toBeTruthy());
    expect(location.pathname).toBe("/password");
    expect(screen.getByText(t("nav.records"))).toBeTruthy();
    await vi.waitFor(() => expect(location.pathname).toBe("/"), { timeout: 4000 });
    expect(asked.filter((one) => one.url === "/api/auth/password/").map((one) => one.method)).toEqual(["POST"]);
    expect(asked.filter((one) => one.url === "/api/me/")).toHaveLength(1);
  });
});

describe("a result page opened by its address", () => {
  it("asks for the round and its score while it still asks who is signed in", async () => {
    localStorage.setItem(SIGNED_IN_KEY, "1");
    history.replaceState(null, "", "/rounds/77/result");
    const asked: string[] = [];
    let answerMe: (response: Response) => void = () => undefined;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      asked.push(url);
      if (url === "/api/me/") return new Promise<Response>((resolve) => { answerMe = resolve; });
      return json(404, { errors: [{ path: "", code: "not_found" }] });
    }));
    render(<App />);
    await settle();
    expect(asked).toEqual(expect.arrayContaining(["/api/me/", "/api/rounds/77/", "/api/rounds/77/score/"]));
    answerMe(json(200, { user: "learner", is_staff: false, must_change_password: false }));
    await settle();
    expect(asked.filter((url) => url === "/api/rounds/77/score/").length).toBe(1);
  });
});
