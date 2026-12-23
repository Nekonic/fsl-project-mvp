import { refuse, reply, type Fixture } from "../fixture";

const SIGNED_OUT_VARIANTS = ["signed-out", "wrong-password", "pending", "too-many", "username-taken", "weak-password", "turnstile-failed"];
const SANDBOX_VARIANTS = ["sandbox", "sandbox-created", "sandbox-running"];
const BACK_TO_SIGNED_IN = { "Set-Cookie": "mock_variant=; Path=/; Max-Age=0" };

function signedInAs(user: string) {
  return { user, is_staff: true, must_change_password: false, approved: true, pending_accounts: 1 };
}

function signedOutMe(variant: string): Fixture {
  return refuse("get", "/api/me/", 401, [{ path: "", code: "not_signed_in" }], { variant });
}

function signInFromSignedOut(): Fixture {
  return {
    method: "post",
    path: "/api/auth/login/",
    variant: "signed-out",
    answer: (asked) => ({
      status: 200,
      body: signedInAs((asked.body as { username?: string } | undefined)?.username ?? "learner-one"),
      headers: BACK_TO_SIGNED_IN,
    }),
  };
}

export const fixtures = [
  reply("get", "/api/auth/csrf/", { ok: true }),
  reply("get", "/api/me/", { user: "learner-one", is_staff: true, must_change_password: false, approved: true, pending_accounts: 1 }),
  ...SIGNED_OUT_VARIANTS.map(signedOutMe),
  reply("get", "/api/me/", { user: "learner-two", is_staff: false, must_change_password: false, approved: true, pending_accounts: null }, { variant: "learner" }),
  reply("get", "/api/me/", { user: "learner-two", is_staff: false, must_change_password: false, approved: true, pending_accounts: null }, { variant: "allocation-free" }),
  reply("get", "/api/me/", { user: "learner-two", is_staff: false, must_change_password: false, approved: true, pending_accounts: null }, { variant: "allocation-running" }),
  ...SANDBOX_VARIANTS.map((variant) => reply("get", "/api/me/", { user: "learner-two", is_staff: false, must_change_password: false, approved: true, pending_accounts: null }, { variant })),
  reply("post", "/api/auth/login/", (asked) => signedInAs(asked.body?.username ?? "learner-one")),
  signInFromSignedOut(),
  refuse("post", "/api/auth/login/", 400, [{ path: "", code: "wrong_credentials" }], { variant: "wrong-password" }),
  refuse("post", "/api/auth/login/", 403, [{ path: "", code: "account_pending" }], { variant: "pending" }),
  refuse("post", "/api/auth/login/", 429, [{ path: "", code: "too_many" }], { variant: "too-many" }),
  reply("post", "/api/auth/logout/", undefined, { status: 204 }),
  reply("get", "/api/auth/signup/", { turnstile_site_key: "" }),
  refuse("post", "/api/auth/signup/", 400, [{ path: "turnstile", code: "turnstile_failed" }], { variant: "turnstile-failed" }),
  reply("post", "/api/auth/signup/", (asked) => ({ user: asked.body?.username ?? "new-learner", approved: false }), { status: 201 }),
  refuse("post", "/api/auth/signup/", 400, [{ path: "username", code: "username_taken" }], { variant: "username-taken" }),
  refuse("post", "/api/auth/signup/", 403, [{ path: "", code: "sign_up_internal_only" }], { variant: "outside" }),
  refuse("post", "/api/auth/signup/", 400, [
    { path: "password", code: "password_too_short", params: { min_length: 8 } },
    { path: "password", code: "password_entirely_numeric" },
  ], { variant: "weak-password" }),
];
