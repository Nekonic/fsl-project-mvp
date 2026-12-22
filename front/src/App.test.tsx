import { fireEvent, render, screen } from "@testing-library/preact";
import { describe, expect, it, vi } from "vitest";
import { App, SIGNED_IN_KEY } from "./App";
import { t } from "./strings";

const LEARNER = { user: "learner", is_staff: false, must_change_password: false, approved: true };

type Answers = Record<string, () => Response | Promise<Response>>;

function json(status: number, body: unknown): Response {
  return new Response(status === 204 ? null : JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

const refusal = (status: number, code: string) => json(status, { errors: [{ path: "", code }] });

function serve(answers: Answers = {}) {
  const calls: string[] = [];
  const sent: Record<string, unknown> = {};
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    calls.push(`${init?.method ?? "GET"} ${url}`);
    if (init?.body) sent[url] = JSON.parse(String(init.body));
    if (answers[url]) return answers[url]();
    return json(200, url === "/api/me/" ? LEARNER : []);
  }));
  return { calls, sent };
}

async function settle(): Promise<void> {
  for (let turn = 0; turn < 20; turn += 1) await new Promise((resolve) => setTimeout(resolve, 0));
}

async function open(address: string, signedInBefore = true) {
  document.cookie = "cr_csrf=token";
  if (signedInBefore) localStorage.setItem(SIGNED_IN_KEY, "1");
  history.replaceState(null, "", address);
  const shown = render(<App />);
  await settle();
  return shown;
}

function type(label: string, value: string): void {
  fireEvent.input(screen.getByLabelText(label), { target: { value } });
}

describe("who may open a page", () => {
  it.each([
    ["/login", "/login", null],
    ["/signup", "/signup", null],
    ["/rounds/483/defence#waf", "/login", "/rounds/483/defence#waf"],
  ])("takes a visitor who never signed in from %s to %s, without asking who they are", async (address, page, back) => {
    const { calls } = serve();
    await open(address, false);
    expect(location.pathname).toBe(page);
    expect(new URLSearchParams(location.search).get("next")).toBe(back);
    expect(calls).not.toContain("GET /api/me/");
  });

  it.each(["/staff", "/staff/wargames", "/staff/wargames/w1?tab=problems&problem=1", "/staff/users", "/staff/range"])("sends a learner at %s home, where the menu names no staff page", async (address) => {
    serve();
    await open(address);
    expect(location.pathname).toBe("/");
    expect(document.querySelector(".side-menu")).toBeNull();
    expect([...document.querySelectorAll(".topnav-links a, .topnav-links button")].map((link) => link.textContent))
      .toEqual([t("nav.records"), t("nav.access"), t("nav.password"), t("auth.sign_out")]);
  });

  it.each([
    ["keeps the sign-in of a browser whose server was down", 503, "/"],
    ["forgets the sign-in of an account that was refused", 403, "/login"],
  ])("%s, at the next visit", async (_name, status, page) => {
    serve({ "/api/me/": () => refusal(status, "refused") });
    const first = await open("/");
    first.unmount();
    serve();
    history.replaceState(null, "", "/");
    render(<App />);
    await settle();
    expect(location.pathname).toBe(page);
  });
});

describe("a session", () => {
  it("starts with one sign-in request, and the next visit to the sign-in page goes home", async () => {
    const { calls, sent } = serve({
      "/api/auth/csrf/": () => {
        document.cookie = "cr_csrf=token";
        return json(200, { ok: true });
      },
      "/api/auth/login/": () => json(200, LEARNER),
    });
    history.replaceState(null, "", "/login");
    const shown = render(<App />);
    await settle();
    type(t("auth.username"), "learner");
    type(t("auth.password"), "violet-harbour-1187");
    fireEvent.submit(shown.container.querySelector("form")!);
    await vi.waitFor(() => expect(location.pathname).toBe("/"));
    expect(calls.slice(0, 2)).toEqual(["GET /api/auth/csrf/", "POST /api/auth/login/"]);
    expect(sent["/api/auth/login/"]).toMatchObject({ username: "learner", password: "violet-harbour-1187" });
    shown.unmount();
    history.replaceState(null, "", "/login");
    render(<App />);
    await settle();
    expect(location.pathname).toBe("/");
  });

  it("ends once at 로그아웃, on the sign-in page, and asks for nothing more", async () => {
    let signedIn = true;
    const { calls } = serve({
      "/api/auth/logout/": () => {
        signedIn = false;
        return json(204, null);
      },
      "/api/wargames/": () => (signedIn ? json(200, []) : refusal(401, "not_signed_in")),
    });
    await open("/");
    fireEvent.click(screen.getByText(t("auth.sign_out")));
    await settle();
    expect(location.pathname + location.search).toBe("/login");
    expect(calls.at(-1)).toBe("POST /api/auth/logout/");
  });

  it("goes to sign in once when any call says it is gone, and asks for nothing more", async () => {
    const { calls } = serve({ "/api/problems/": () => refusal(401, "not_signed_in") });
    await open("/");
    expect(location.pathname).toBe("/login");
    const asked = calls.length;
    await settle();
    expect(calls).toHaveLength(asked);
  });

  it("holds an account with a temporary password on the password form, and lets it go home after the change", async () => {
    let mustChange = true;
    const me = () => json(200, { ...LEARNER, must_change_password: mustChange });
    const { sent } = serve({
      "/api/me/": me,
      "/api/auth/password/": () => {
        mustChange = false;
        return me();
      },
    });
    const shown = await open("/records");
    expect(location.pathname).toBe("/password");
    expect(screen.queryByText(t("nav.records"))).toBeNull();
    expect(screen.getByText(t("auth.sign_out"))).toBeTruthy();
    type(t("password.temporary"), "temporary-one");
    type(t("password.new"), "violet-harbour-1187");
    fireEvent.submit(shown.container.querySelector("form")!);
    await vi.waitFor(() => expect(screen.getByText(t("password.changed"))).toBeTruthy());
    expect(sent["/api/auth/password/"]).toEqual({ current_password: "temporary-one", new_password: "violet-harbour-1187" });
    expect(screen.getByText(t("nav.records"))).toBeTruthy();
    await vi.waitFor(() => expect(location.pathname).toBe("/"), { timeout: 4000 });
  });
});

describe("a result page opened by its address", () => {
  it("reads the round and its score once each, while it still asks who is signed in", async () => {
    let answerMe: (response: Response) => void = () => undefined;
    const { calls } = serve({
      "/api/me/": () => new Promise((resolve) => { answerMe = resolve; }),
      "/api/rounds/77/": () => refusal(404, "not_found"),
      "/api/rounds/77/score/": () => refusal(404, "not_found"),
    });
    await open("/rounds/77/result");
    expect(calls).toEqual(expect.arrayContaining(["GET /api/me/", "GET /api/rounds/77/", "GET /api/rounds/77/score/"]));
    answerMe(json(200, LEARNER));
    await settle();
    expect(calls.filter((call) => call === "GET /api/rounds/77/score/")).toHaveLength(1);
  });
});
