import { cleanup, fireEvent, render } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { SessionContext } from "../../api/hooks";
import { t } from "../../strings";
import { Range } from "./Range";
import { standingOf, Users } from "./Users";

function json(body: unknown): Response {
  return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("Users", () => {
  const me = { user: "operator", approved: true, is_staff: true, matchups: ["pvp", "def_vs_bot", "atk_vs_bot"] };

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
      <SessionContext.Provider value={{ me, loading: false, reload: () => undefined }}>
        <Users params={{}} />
      </SessionContext.Provider>,
    );
    await vi.waitFor(() => expect(page.container.textContent).toContain("learner-one"));
    const disables = [...page.container.querySelectorAll("button")].filter((button) => button.textContent === t("users.disable"));
    expect(disables.length).toBe(1);
    expect(page.container.textContent).toContain(t("users.self"));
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
      <SessionContext.Provider value={{ me, loading: false, reload: () => undefined }}>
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
      <SessionContext.Provider value={{ me, loading: false, reload: () => undefined }}>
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

  it("keeps a disabled account apart from one waiting for approval", () => {
    const account = { username: "x", email: "x@example.com", approved: false, is_staff: false, joined: "2026-01-01T00:00:00Z" };
    expect(standingOf({ ...account, disabled: true })).toBe("disabled");
    expect(standingOf({ ...account, disabled: false })).toBe("pending");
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

  it("says the pool fill reads every slot from OpenStack and about how long that takes while it runs", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/staff/range/pool/" && init?.method === "POST") return new Promise<Response>(() => undefined);
      if (url === "/api/staff/range/") return json({ slots: [] });
      if (url === "/api/staff/wargames/") return json([]);
      return new Promise<Response>(() => undefined);
    }));
    const page = render(<Range params={{}} />);
    const fill = await vi.waitFor(() => {
      const found = [...page.container.querySelectorAll("button")].find((button) => button.textContent === t("range.op.fill"));
      expect(found).toBeDefined();
      return found as HTMLButtonElement;
    });
    expect(page.container.textContent).not.toContain(t("range.op_busy.fill"));
    fireEvent.click(fill);
    await vi.waitFor(() => expect(page.container.textContent).toContain(t("range.op_busy.fill")));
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

  it("sets the probes card's lead in its own padded band under the head", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/staff/range/") return json({ slots: [] });
      if (url === "/api/staff/wargames/") return json([]);
      return new Promise<Response>(() => undefined);
    }));
    const page = render(<Range params={{}} />);
    await vi.waitFor(() => expect(page.container.textContent).toContain(t("range.recording_lead")));
    const lead = [...page.container.querySelectorAll(".card-lead")].find((node) => node.textContent === t("range.recording_lead"));
    expect(lead?.previousElementSibling?.classList.contains("card-head")).toBe(true);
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

  it("says what the probes count is and asks before 만들기 takes a slot", async () => {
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
    await vi.waitFor(() => expect(page.container.textContent).toContain(t("range.recording_lead")));
    fireEvent.click(page.getByText(t("range.record")));
    expect(window.confirm).toHaveBeenCalledOnce();
    expect(posted).toEqual([]);
  });
});
