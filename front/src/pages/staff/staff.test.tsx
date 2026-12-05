import { cleanup, fireEvent, render } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { SessionContext } from "../../api/hooks";
import { t } from "../../strings";
import { Problems } from "./Problems";
import { Range } from "./Range";
import { RESET_COLUMN_WIDTH, standingOf, Users } from "./Users";

function json(body: unknown): Response {
  return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("Users", () => {
  const me = { user: "operator", approved: true, is_staff: true, must_change_password: false, opens: ["pvp", "def_vs_bot", "atk_vs_bot"] };

  it("offers no disable button on the signed-in account's own row", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.startsWith("/api/staff/blocks/")) return json([]);
      return json([
        { username: "operator", approved: true, disabled: false, is_staff: true, joined: "2026-01-01T00:00:00Z" },
        { username: "learner-one", approved: true, disabled: false, is_staff: false, joined: "2026-01-02T00:00:00Z" },
      ]);
    }));
    const page = render(
      <SessionContext.Provider value={{ me, loading: false, reload: () => undefined, signedIn: () => undefined }}>
        <Users params={{}} />
      </SessionContext.Provider>,
    );
    await vi.waitFor(() => expect(page.container.textContent).toContain("learner-one"));
    const disables = [...page.container.querySelectorAll("button")].filter((button) => button.textContent === t("users.disable"));
    expect(disables.length).toBe(1);
    expect(page.container.textContent).toContain(t("users.self"));
  });

  it("holds the password column at one width, so a shown temporary password moves no other column (review r41 C4)", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.startsWith("/api/staff/blocks/")) return json([]);
      return json([{ username: "learner-one", email: "one@example.com", approved: true, disabled: false, is_staff: false, joined: "2026-01-02T00:00:00Z" }]);
    }));
    const page = render(
      <SessionContext.Provider value={{ me, loading: false, reload: () => undefined, signedIn: () => undefined }}>
        <Users params={{}} />
      </SessionContext.Provider>,
    );
    await vi.waitFor(() => expect(page.container.textContent).toContain("learner-one"));
    const heading = [...page.container.querySelectorAll("th")].find((cell) => cell.textContent === t("users.col.password"));
    expect(heading?.style.width).toBe(RESET_COLUMN_WIDTH);
  });

  it("asks twice before disabling and offers a disabled account back for use with its email shown", async () => {
    const sent: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (init?.method === "POST") {
        sent.push(url);
        return json({ username: "learner-one", email: "one@example.com", approved: false, disabled: true, is_staff: false, joined: "2026-01-02T00:00:00Z" });
      }
      if (url.startsWith("/api/staff/blocks/")) return json([]);
      return json([
        { username: "learner-one", email: "one@example.com", approved: true, disabled: false, is_staff: false, joined: "2026-01-02T00:00:00Z" },
        { username: "learner-two", email: "two@example.com", approved: false, disabled: true, is_staff: false, joined: "2026-01-03T00:00:00Z" },
      ]);
    }));
    const page = render(
      <SessionContext.Provider value={{ me, loading: false, reload: () => undefined, signedIn: () => undefined }}>
        <Users params={{}} />
      </SessionContext.Provider>,
    );
    await vi.waitFor(() => expect(page.container.textContent).toContain("learner-two"));
    expect(page.container.textContent).toContain("two@example.com");
    const named = (text: string) => [...page.container.querySelectorAll("button")].filter((button) => button.textContent === text);
    expect(named(t("users.enable")).length).toBe(1);
    expect(named(t("users.approve")).length).toBe(0);
    fireEvent.click(named(t("users.disable"))[0] as HTMLButtonElement);
    expect(sent).toEqual([]);
    fireEvent.click(named(t("users.disable_confirm"))[0] as HTMLButtonElement);
    await vi.waitFor(() => expect(sent).toEqual(["/api/staff/users/learner-one/disable/"]));
  });

  it("rejects a waiting sign-up after a second press and takes it off the list", async () => {
    const sent: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (init?.method === "DELETE") {
        sent.push(url);
        return new Response(null, { status: 204 });
      }
      if (url.startsWith("/api/staff/blocks/")) return json([]);
      return json([{ username: "waiting-one", email: "w@example.com", approved: false, disabled: false, is_staff: false, joined: "2026-01-02T00:00:00Z" }]);
    }));
    const page = render(
      <SessionContext.Provider value={{ me, loading: false, reload: () => undefined, signedIn: () => undefined }}>
        <Users params={{}} />
      </SessionContext.Provider>,
    );
    await vi.waitFor(() => expect(page.container.textContent).toContain("waiting-one"));
    const named = (text: string) => [...page.container.querySelectorAll("button")].filter((button) => button.textContent === text);
    fireEvent.click(named(t("users.reject"))[0] as HTMLButtonElement);
    expect(sent).toEqual([]);
    fireEvent.click(named(t("users.reject_confirm"))[0] as HTMLButtonElement);
    await vi.waitFor(() => expect(sent).toEqual(["/api/staff/users/waiting-one/"]));
    await vi.waitFor(() => expect(page.container.textContent).not.toContain("waiting-one"));
  });

  it("deletes an approved or disabled account after a second press that names it, but never the signed-in one (user-orders #128)", async () => {
    const sent: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (init?.method === "DELETE") {
        sent.push(url);
        return url.includes("learner-two") ? new Response(JSON.stringify({ errors: [{ path: "", code: "account_in_play" }] }), { status: 409, headers: { "Content-Type": "application/json" } }) : new Response(null, { status: 204 });
      }
      if (url.startsWith("/api/staff/blocks/")) return json([]);
      return json([
        { username: "operator", email: "op@example.com", approved: true, disabled: false, is_staff: true, joined: "2026-01-01T00:00:00Z" },
        { username: "learner-one", email: "one@example.com", approved: true, disabled: false, is_staff: false, joined: "2026-01-02T00:00:00Z" },
        { username: "learner-two", email: "two@example.com", approved: false, disabled: true, is_staff: false, joined: "2026-01-03T00:00:00Z" },
      ]);
    }));
    const page = render(
      <SessionContext.Provider value={{ me, loading: false, reload: () => undefined, signedIn: () => undefined }}>
        <Users params={{}} />
      </SessionContext.Provider>,
    );
    await vi.waitFor(() => expect(page.container.textContent).toContain("learner-two"));
    const named = (text: string) => [...page.container.querySelectorAll("button")].filter((button) => button.textContent === text);
    expect(named(t("users.delete")).length).toBe(2);
    expect(named(t("users.delete"))[0]?.className).toContain("btn-danger");
    fireEvent.click(named(t("users.delete"))[0] as HTMLButtonElement);
    expect(sent).toEqual([]);
    expect(page.container.textContent).toContain(t("users.delete_warning", { username: "learner-one" }));
    fireEvent.click(named(t("users.delete_confirm"))[0] as HTMLButtonElement);
    await vi.waitFor(() => expect(page.container.textContent).not.toContain("learner-one"));
    fireEvent.click(named(t("users.delete"))[0] as HTMLButtonElement);
    fireEvent.click(named(t("users.delete_confirm"))[0] as HTMLButtonElement);
    await vi.waitFor(() => expect(page.container.textContent).toContain(t("error.account_in_play")));
    expect(sent).toEqual(["/api/staff/users/learner-one/", "/api/staff/users/learner-two/"]);
    expect(page.container.textContent).toContain("learner-two");
  });

  it("keeps a disabled account apart from one waiting for approval", () => {
    const account = { username: "x", email: "x@example.com", approved: false, is_staff: false, joined: "2026-01-01T00:00:00Z" };
    expect(standingOf({ ...account, disabled: true })).toBe("disabled");
    expect(standingOf({ ...account, disabled: false })).toBe("pending");
  });
});

describe("Problems", () => {
  it("shows the problem list only once the wargames are read, under the wargame's screen name and never its internal id (review r49 B6)", async () => {
    let answerWargames: (() => void) | undefined;
    const seen: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/staff/problems/") return json([{ id: 4, wargame: "board", title: "Search", side: "defence", published: true }]);
      if (url === "/api/staff/wargames/") {
        await new Promise<void>((done) => { answerWargames = done; });
        return json([{ id: "board", title: "board", cards: [], objectives: [] }]);
      }
      return new Promise<Response>(() => undefined);
    }));
    const page = render(<Problems params={{}} />);
    const watch = new MutationObserver(() => seen.push(page.container.textContent ?? ""));
    watch.observe(page.container, { childList: true, subtree: true, characterData: true });
    await vi.waitFor(() => expect(answerWargames).toBeDefined());
    await new Promise((done) => setTimeout(done, 20));
    expect(page.container.textContent).not.toContain("Search");
    answerWargames?.();
    await vi.waitFor(() => expect(page.container.textContent).toContain("Search"));
    watch.disconnect();
    expect(page.container.textContent).toContain(t("wargame.board"));
    expect(seen.some((text) => /(^|[^.])board(?!\.com)/.test(text.replaceAll(t("wargame.board"), "")))).toBe(false);
  });
});

describe("Range", () => {
  it("says the servers are being read while the pool has not answered, instead of a bare dash", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/staff/range/pool/") return new Promise<Response>(() => undefined);
      if (url === "/api/staff/range/") {
        return json({ slots: [{ slot: 1, wargame: "board", allocation: 7, refill: { state: "idle", reason: "" } }] });
      }
      if (url === "/api/staff/wargames/") return json([]);
      return new Promise<Response>(() => undefined);
    }));
    const page = render(<Range params={{}} />);
    await vi.waitFor(() => expect(page.container.textContent).toContain(t("range.servers_reading")));
  });


  it("links a slot's allocation to its range page", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/staff/range/") {
        return json({ slots: [{ slot: 1, wargame: "board", allocation: 895, refill: { state: "idle", reason: "" } }] });
      }
      if (url === "/api/staff/wargames/") return json([]);
      return new Promise<Response>(() => undefined);
    }));
    const page = render(<Range params={{}} />);
    await vi.waitFor(() => expect(page.container.textContent).toContain(t("allocation.name", { allocation: 895 })));
    const link = [...page.container.querySelectorAll("a")].find((one) => one.textContent === t("allocation.name", { allocation: 895 }));
    expect(link?.getAttribute("href")).toBe("/allocations/895");
  });


  it("shows the probes a wargame already has when this page started no recording", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/staff/range/") return json({ slots: [] });
      if (url === "/api/staff/wargames/") {
        return json([{ id: "board", title: "board", image: "", public_url: "", hosts: [], objective_model: "", case_file: "", default_traffic: null,
          waf_files: [], cards: [], objectives: [], probe_cases: [], probes: { recorded_at: "2026-11-23T09:58:53Z", recorded: 18, total: 20 } }]);
      }
      return new Promise<Response>(() => undefined);
    }));
    const page = render(<Range params={{}} />);
    await vi.waitFor(() => expect(page.container.textContent).toContain("18/20"));
    expect(page.container.textContent).toContain(t("range.probe_state.recorded"));
  });

  it("asks before 만들기 takes a slot, with no lead line explaining the button", async () => {
    const posted: string[] = [];
    vi.stubGlobal("confirm", vi.fn(() => false));
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (init?.method === "POST") posted.push(url);
      if (url === "/api/staff/range/") return json({ slots: [] });
      if (url === "/api/staff/wargames/") {
        return json([{ id: "board", title: "board", image: "", public_url: "", hosts: [], objective_model: "", case_file: "", default_traffic: null,
          waf_files: [], cards: [], objectives: [], probe_cases: [], probes: { recorded_at: "2026-11-23T09:58:53Z", recorded: 18, total: 18 } }]);
      }
      return new Promise<Response>(() => undefined);
    }));
    const page = render(<Range params={{}} />);
    await vi.waitFor(() => expect(page.container.textContent).toContain("18/18"));
    fireEvent.click(page.getByText(t("range.record")));
    expect(window.confirm).toHaveBeenCalledOnce();
    expect(posted).toEqual([]);
  });
});

describe("Users password reset", () => {
  const me = { user: "operator", approved: true, is_staff: true, must_change_password: false };

  it("resets a learner's password after a second press, shows the temporary one and offers no reset on staff rows", async () => {
    const sent: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (init?.method === "POST") {
        sent.push(url);
        return json({ username: "learner-one", temporary_password: "tmp-Xy7-placeholder" });
      }
      if (url.startsWith("/api/staff/blocks/")) return json([]);
      return json([
        { username: "operator", email: "op@example.com", approved: true, disabled: false, is_staff: true, joined: "2026-01-01T00:00:00Z" },
        { username: "learner-one", email: "one@example.com", approved: true, disabled: false, is_staff: false, joined: "2026-01-02T00:00:00Z" },
      ]);
    }));
    const page = render(
      <SessionContext.Provider value={{ me, loading: false, reload: () => undefined, signedIn: () => undefined }}>
        <Users params={{}} />
      </SessionContext.Provider>,
    );
    await vi.waitFor(() => expect(page.container.textContent).toContain("learner-one"));
    const named = (text: string) => [...page.container.querySelectorAll("button")].filter((button) => button.textContent === text);
    expect(named(t("users.reset")).length).toBe(1);
    fireEvent.click(named(t("users.reset"))[0] as HTMLButtonElement);
    expect(sent).toEqual([]);
    fireEvent.click(named(t("users.reset_confirm"))[0] as HTMLButtonElement);
    await vi.waitFor(() => expect(page.container.textContent).toContain("tmp-Xy7-placeholder"));
    expect(sent).toEqual(["/api/staff/users/learner-one/password/"]);
  });
});
