import { fireEvent, render, screen } from "@testing-library/preact";
import type { FunctionComponent } from "preact";
import { describe, expect, it, vi } from "vitest";
import { SessionContext } from "../api/hooks";
import type { PageProps } from "../routes";
import { t, tFor } from "../strings";
import { field, type } from "../testing/page";
import { json, nothing, refusal, serve, type Answer } from "../testing/serve";
import { Login, safeNext } from "./Login";
import { Password } from "./Password";
import { Signup } from "./Signup";

const served = (answers: Record<string, Answer>) => serve(answers, "", nothing);
const sent = ({ calls }: ReturnType<typeof served>) => calls.map(({ body }) => body).filter(Boolean);

function open(Page: FunctionComponent<PageProps>, signedIn: (me: object) => void = () => undefined) {
  return render(
    <SessionContext.Provider value={{ me: undefined, loading: false, reload: () => undefined, signedIn }}>
      <Page params={{}} />
    </SessionContext.Provider>,
  );
}

const input = (label: string) => field(document.body, label);
const errorUnder = (label: string) => input(label).closest("label")!.querySelector(".field-error")?.textContent;
const submitButton = () => document.querySelector<HTMLButtonElement>("button[type=submit]")!;

describe("the password form", () => {
  it("says under each field why that field was refused", async () => {
    served({ "POST /api/auth/password/": () => json({ errors: [{ path: "current_password", code: "wrong_password" }, { path: "new_password", code: "password_too_common" }] }, 400) });
    open(Password);
    type(input(t("password.current")), "old-one");
    type(input(t("password.new")), "password");
    fireEvent.submit(document.querySelector("form")!);
    await vi.waitFor(() => expect(errorUnder(t("password.current"))).toBe(tFor("error", "wrong_password")));
    expect(errorUnder(t("password.new"))).toBe(tFor("error", "password_too_common"));
  });
});

it.each([
  ["the sign-up form", Signup, "auth.password"],
  ["the password form", Password, "password.new"],
] as const)("%s shows the new password that was typed on one press, and hides it on the next", async (_name, Page, label) => {
  served({});
  open(Page);
  type(input(t(label)), "violet-harbour-1187");
  const seen = () => [input(t(label)).type, input(t(label)).value];
  expect(seen()).toEqual(["password", "violet-harbour-1187"]);
  fireEvent.click(screen.getByText(t("auth.password_show")));
  expect(seen()).toEqual(["text", "violet-harbour-1187"]);
  fireEvent.click(screen.getByText(t("auth.password_hide")));
  expect(seen()).toEqual(["password", "violet-harbour-1187"]);
});

describe("the sign-up form", () => {
  it("drops a field's refusal once that field is changed, and keeps the others", async () => {
    served({ "POST /api/auth/signup/": () => json({ errors: [{ path: "username", code: "username_taken" }, { path: "email", code: "invalid" }] }, 400) });
    open(Signup);
    await vi.waitFor(() => expect(submitButton().disabled).toBe(false));
    expect(document.querySelector(".turnstile")).toBeNull();
    type(input(t("auth.username")), "taken");
    fireEvent.submit(document.querySelector("form")!);
    await vi.waitFor(() => expect(errorUnder(t("auth.username"))).toBe(t("error.username_taken")));
    type(input(t("auth.username")), "taken2");
    expect(errorUnder(t("auth.username"))).toBeUndefined();
    expect(errorUnder(t("auth.email"))).toBe(tFor("error", "invalid"));
  });
});

describe("the Turnstile check", () => {
  const SITE_KEY = { "GET /api/auth/signup/": () => json({ turnstile_site_key: "site-placeholder" }) };

  function widget() {
    const shown: Array<{ sitekey: string; action: string; callback: (token: string) => void }> = [];
    const reset = vi.fn();
    window.turnstile = {
      render: (_where, options) => `widget-${shown.push(options as (typeof shown)[number])}`,
      reset,
      remove: () => undefined,
    };
    return { shown, reset };
  }

  it("holds the sign-up until it gives a token, and asks for a new one after a refusal has used it", async () => {
    const { shown, reset } = widget();
    const answers = [refusal(400, "username_taken", "username"), json({ user: "newcomer", approved: false }, 201)];
    const asked = served({ ...SITE_KEY, "POST /api/auth/signup/": () => answers.shift()! });
    open(Signup);
    await vi.waitFor(() => expect(shown).toEqual([expect.objectContaining({ sitekey: "site-placeholder", action: "signup" })]));
    type(input(t("auth.username")), "newcomer");
    fireEvent.submit(document.querySelector("form")!);
    expect(submitButton().disabled).toBe(true);
    shown[0]!.callback("first");
    await vi.waitFor(() => expect(submitButton().disabled).toBe(false));
    fireEvent.submit(document.querySelector("form")!);
    await vi.waitFor(() => expect(errorUnder(t("auth.username"))).toBe(t("error.username_taken")));
    expect(submitButton().disabled).toBe(true);
    expect(reset).toHaveBeenCalledTimes(1);
    shown[0]!.callback("second");
    await vi.waitFor(() => expect(submitButton().disabled).toBe(false));
    fireEvent.submit(document.querySelector("form")!);
    expect(await screen.findByText(t("signup.pending"))).toBeTruthy();
    const typed = { email: "", username: "newcomer", password: "" };
    expect(sent(asked)).toEqual([{ ...typed, turnstile: "first" }, { ...typed, turnstile: "second" }]);
  });

  it("says that it could not be loaded, where the grey button would say nothing", async () => {
    served(SITE_KEY);
    const added = vi.spyOn(document.head, "appendChild").mockImplementation((script) => script);
    open(Signup);
    await vi.waitFor(() => expect(added).toHaveBeenCalled());
    expect(screen.queryByText(t("auth.check_unloaded"))).toBeNull();
    fireEvent.error(added.mock.calls[0]![0] as HTMLScriptElement);
    expect(await screen.findByText(t("auth.check_unloaded"))).toBeTruthy();
    expect(submitButton().disabled).toBe(true);
  });

  it("comes into the sign-in only when the API asks for it, and its token sends the sign-in again", async () => {
    const { shown } = widget();
    const me = { user: "operator", is_staff: true, must_change_password: false, approved: true, pending_accounts: null };
    const refusals = [refusal(401, "wrong_credentials"), refusal(400, "turnstile_required", "turnstile")];
    const asked = served({ ...SITE_KEY, "POST /api/auth/login/": () => refusals.shift() ?? json(me) });
    const signedIn = vi.fn();
    open(Login, signedIn);
    type(input(t("auth.username")), "operator");
    type(input(t("auth.password")), "long-enough-pass");
    fireEvent.submit(document.querySelector("form")!);
    await screen.findByText(t("error.wrong_credentials"));
    expect(asked.called).toEqual(["POST /api/auth/login/"]);
    fireEvent.submit(document.querySelector("form")!);
    await vi.waitFor(() => expect(shown).toEqual([expect.objectContaining({ sitekey: "site-placeholder", action: "signin" })]));
    expect(screen.getByText(t("error.turnstile_required"))).toBeTruthy();
    expect(submitButton().disabled).toBe(true);
    shown[0]!.callback("token-placeholder");
    await vi.waitFor(() => expect(signedIn).toHaveBeenCalledWith(me));
    const typed = { username: "operator", password: "long-enough-pass" };
    expect(sent(asked)).toEqual([{ ...typed, turnstile: "" }, { ...typed, turnstile: "" }, { ...typed, turnstile: "token-placeholder" }]);
  });
});

describe("the page opened after signing in", () => {
  it.each([
    ["/site/12/w1.example/posts/1/?q=a", "/site/12/w1.example/posts/1/?q=a"],
    [null, "/"],
    ["//evil.example/", "/"],
    ["/\\evil.example/", "/"],
    ["/login/?next=/", "/"],
    ["http://evil.example/site/12/w1.example/", "/"],
  ])("is, for an asked address of %s, %s", (next, page) => {
    expect(safeNext(next)).toBe(page);
  });
});
