import { fireEvent, render, screen } from "@testing-library/preact";
import type { FunctionComponent } from "preact";
import { describe, expect, it, vi } from "vitest";
import { SessionContext } from "../api/hooks";
import type { PageProps } from "../routes";
import { ROUNDS_STREAM_PATH } from "../api/watch";
import { t, tFor } from "../strings";
import { sayOn } from "../testing/fakeEventSource";
import { downloads, field, settled, type } from "../testing/page";
import { json, nothing, refusal, serve, type Answer } from "../testing/serve";
import { rememberWargames } from "../wargame";
import { Access } from "./Access";
import { Login, safeNext } from "./Login";
import { Password } from "./Password";
import { Signup } from "./Signup";

const PLAYER = "kim/a b-long-name";

const served = (answers: Record<string, Answer>) => serve(answers, "", nothing);
const sent = ({ calls }: ReturnType<typeof served>) => calls.map(({ body }) => body).filter(Boolean);

function open(Page: FunctionComponent<PageProps>, signedIn: (me: object) => void = () => undefined) {
  const me = Page === Access ? { user: PLAYER, approved: true, is_staff: false, must_change_password: false, pending_accounts: null } : undefined;
  return render(
    <SessionContext.Provider value={{ me, loading: false, reload: () => undefined, signedIn }}>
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

describe("the VPN profile", () => {
  const HELD = {
    public_key: "pub", server_public_key: "srv", address: "10.200.0.2", port: 51820, endpoint: "range:51820",
    targets: [{ wargame: "w1", url: "https://w1.example/" }], created: "2026-01-01T00:00:00Z", attached_round: 12,
  };
  const ISSUED = "[Interface]\nPrivateKey = secret\n";

  function vpn(held: boolean, more: Partial<typeof HELD> | { attached_round: null } = {}) {
    let holds = held;
    return served({
      "GET /api/vpn/profile/": () => (holds ? json({ ...HELD, ...more }) : json(undefined, 204)),
      "POST /api/vpn/profile/": () => {
        holds = true;
        return json({ ...HELD, profile: ISSUED }, 201);
      },
      "DELETE /api/vpn/profile/": () => {
        holds = false;
        return json(undefined, 204);
      },
    });
  }
  const vpnCalls = (calls: string[]) => calls.filter((call) => call.endsWith("/api/vpn/profile/")).map((call) => call.split(" ")[0]);

  it("shows its address, the round it is attached to and the sites it reaches", async () => {
    vpn(true);
    rememberWargames([{ id: "w1", name: "First wargame" }]);
    open(Access);
    for (const shown of ["10.200.0.2", "range:51820", t("round.name", { round: 12 }), "w1 First wargame", "https://w1.example/"]) {
      expect(await screen.findByText(shown)).toBeTruthy();
    }
  });

  it("names no round while it is attached to none", async () => {
    vpn(true, { attached_round: null });
    open(Access);
    await screen.findByText("range:51820");
    expect(screen.queryByText(t("access.vpn.attached"))).toBeNull();
  });

  it("is issued on one press to a learner who holds none, and saved as a file WireGuard takes", async () => {
    const { called } = vpn(false);
    const saved = downloads();
    open(Access);
    await vi.waitFor(() => expect(document.querySelector(".loading")).toBeNull());
    expect(screen.queryByText(t("access.vpn.revoke"))).toBeNull();
    expect(screen.getByText(t("access.vpn.when"))).toBeTruthy();
    fireEvent.click(screen.getByText(t("access.vpn.issue")));
    fireEvent.click(await screen.findByText(t("access.vpn.download")));
    expect(screen.queryByText(t("access.vpn.when"))).toBeNull();
    expect(screen.getByText(t("access.vpn.once"))).toBeTruthy();
    expect(saved.map((file) => file.name)).toEqual(["cr-kimab-long-n.conf"]);
    expect(await saved[0]!.text).toBe(ISSUED);
    await vi.waitFor(() => expect(vpnCalls(called)).toEqual(["GET", "POST", "GET"]));
  });

  it("is replaced or revoked only on the second press, and a revoked one is gone from the page", async () => {
    const { called } = vpn(true);
    open(Access);
    fireEvent.click(await screen.findByText(t("access.vpn.reissue")));
    expect(screen.getByText(t("access.vpn.replace_warning")).textContent).toContain("더 접속할 수 없습니다");
    fireEvent.click(screen.getByText(t("access.vpn.revoke")));
    expect(vpnCalls(called)).toEqual(["GET"]);
    fireEvent.click(screen.getByText(t("access.vpn.reissue_confirm")));
    await screen.findByText(t("access.vpn.download"));
    fireEvent.click(screen.getByText(t("access.vpn.revoke_confirm")));
    expect(await screen.findByText(t("access.vpn.issue"))).toBeTruthy();
    expect(screen.queryByText(t("access.vpn.download"))).toBeNull();
    expect(vpnCalls(called).filter((method) => method !== "GET")).toEqual(["POST", "DELETE"]);
  });

  it("says why it was not issued", async () => {
    served({ "GET /api/vpn/profile/": () => json(undefined, 204), "POST /api/vpn/profile/": () => refusal(409, "vpn_ports_full") });
    open(Access);
    await vi.waitFor(() => expect(document.querySelector(".loading")).toBeNull());
    fireEvent.click(screen.getByText(t("access.vpn.issue")));
    expect(await screen.findByText(tFor("error", "vpn_ports_full"))).toBeTruthy();
  });
});

describe("the Kali SSH settings", () => {
  function playing(ssh: object | null, side = "attack", phase = () => "running") {
    served({
      "GET /api/vpn/profile/": () => json(undefined, 204),
      "GET /api/rounds/?mine=true": () => json([{ round: 70, phase: phase(), players: [{ side, client: "human", username: PLAYER }] }]),
      "GET /api/rounds/70/attack/terminal/": () => json({ ws_url: null, ssh, remaining: { total: 0 } }),
    });
    open(Access);
  }

  it("are not there for the defender of the round", async () => {
    playing(null, "defence");
    await settled();
    expect(screen.queryByText(t("access.ssh.title"))).toBeNull();
  });

  it("give the attacker of a running round one command to copy, which writes the key and a config that jumps to the Kali", async () => {
    const copied = vi.fn(async () => undefined);
    vi.stubGlobal("navigator", { clipboard: { writeText: copied } });
    playing({ host: "range.example", port: 2222, user: "jump-70", target_host: "10.30.0.5", target_user: "kali", private_key: "key-placeholder" });
    const command = (await screen.findByText(/ProxyJump/)).textContent!;
    expect(document.querySelectorAll("pre")).toHaveLength(1);
    expect(command).toMatch(/cat > ~\/\.ssh\/cr-round <<'END'\nkey-placeholder\nEND\nchmod 600 ~\/\.ssh\/cr-round\n/);
    expect(command.trimEnd().split("\n").at(-1)).toBe("ssh -F ~/.ssh/cr-round.conf range-box");
    fireEvent.click(screen.getByText(t("lobby.copy")));
    expect(await screen.findByText(t("lobby.copied"))).toBeTruthy();
    expect(copied).toHaveBeenCalledWith(command);
    expect(command).toMatch(/Host range-jump\n {2}HostName range\.example\n {2}Port 2222\n {2}User jump-70\n/);
    expect(command).toMatch(/Host range-box\n {2}HostName 10\.30\.0\.5\n {2}User kali\n {2}HostKeyAlias range-box-70\n {2}ProxyJump range-jump\n/);
  });

  it("are a PowerShell command on Windows, and the other one a press away", async () => {
    vi.stubGlobal("navigator", { userAgent: "Mozilla/5.0 (Windows NT 10.0; Win64; x64)" });
    playing({ host: "range.example", port: 2222, user: "jump-70", target_host: "10.30.0.5", target_user: "kali", private_key: "key-placeholder" });
    const command = () => document.querySelector("pre")?.textContent ?? "";
    await vi.waitFor(() => expect(command()).toContain("$text = @'\nkey-placeholder\n'@\n[IO.File]::WriteAllText(\"$HOME/.ssh/cr-round\", "));
    expect(command().trimEnd().split("\n").slice(-2)).toEqual(['cd "$HOME/.ssh"', "ssh -F cr-round.conf range-box"]);
    fireEvent.click(screen.getByLabelText(t("access.ssh.shell.unix")));
    await vi.waitFor(() => expect(command()).toContain("chmod 600"));
    expect(document.querySelectorAll("pre")).toHaveLength(1);
  });

  it("say when they come before the round starts, and are there once it has, on the page left open", async () => {
    let phase = "created";
    playing({ host: "range.example", private_key: "key-placeholder" }, "attack", () => phase);
    expect(await screen.findByText(t("access.ssh.when"))).toBeTruthy();
    phase = "running";
    sayOn(ROUNDS_STREAM_PATH, { settled: false });
    expect(await screen.findByText(/key-placeholder/)).toBeTruthy();
    expect(screen.queryByText(t("access.ssh.when"))).toBeNull();
  });

  it("and the VPN card follow a round together, on the page the profile was just issued on", async () => {
    const PROFILE = { address: "10.200.0.2", endpoint: "range:51820", attached_round: null as number | null, targets: [] as object[] };
    let [phase, holds] = ["created", false];
    let profile = PROFILE;
    served({
      "GET /api/vpn/profile/": () => (holds ? json(profile) : json(undefined, 204)),
      "POST /api/vpn/profile/": () => {
        holds = true;
        return json({ ...PROFILE, profile: "[Interface]" }, 201);
      },
      "GET /api/rounds/?mine=true": () => json([{ round: 70, phase, players: [{ side: "attack", client: "human", username: PLAYER }] }]),
      "GET /api/rounds/70/attack/terminal/": () => json({ ws_url: null, ssh: { host: "range.example", private_key: "key-placeholder" }, remaining: { total: 0 } }),
    });
    open(Access);
    fireEvent.click(await screen.findByText(t("access.vpn.issue")));
    await screen.findByText("[Interface]");
    const shown = () => ["key-placeholder", t("access.vpn.attached"), "https://w1.example/", t("access.ssh.when")].filter((text) => screen.queryByText(text, { exact: text !== "key-placeholder" }));
    await vi.waitFor(() => expect(shown()).toEqual([t("access.ssh.when")]));
    phase = "running";
    profile = { ...PROFILE, attached_round: 70, targets: [{ wargame: "w1", url: "https://w1.example/" }] };
    sayOn(ROUNDS_STREAM_PATH, { settled: false });
    await vi.waitFor(() => expect(shown()).toEqual(["key-placeholder", t("access.vpn.attached"), "https://w1.example/"]));
    phase = "ended";
    sayOn(ROUNDS_STREAM_PATH, { settled: false });
    await vi.waitFor(() => expect(shown()).toEqual([t("access.ssh.when")]));
    expect(screen.getByText("[Interface]")).toBeTruthy();
  });

  it("leave the VPN card as it is while a round's change is read, for a learner who holds no profile", async () => {
    let reading = false;
    const { called } = served({ "GET /api/vpn/profile/": () => (reading ? new Promise<Response>(() => undefined) : json(undefined, 204)) });
    open(Access);
    expect(await screen.findByText(t("access.vpn.when"))).toBeTruthy();
    reading = true;
    sayOn(ROUNDS_STREAM_PATH, { settled: false });
    await vi.waitFor(() => expect(called.filter((call) => call === "GET /api/vpn/profile/")).toHaveLength(2));
    await settled();
    expect(screen.getByText(t("access.vpn.when"))).toBeTruthy();
    expect(document.querySelector(".loading")).toBeNull();
  });

  it("say that SSH is closed when the round gives none", async () => {
    playing(null);
    expect(await screen.findByText(t("access.ssh.closed"))).toBeTruthy();
    expect(screen.queryByText(t("lobby.copy"))).toBeNull();
  });
});
