import { cleanup, fireEvent, render } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { SessionContext } from "../../api/hooks";
import { t } from "../../strings";
import { Postures } from "./Postures";
import { Problems } from "./Problems";
import { FakeEventSource, sayOn } from "../../testing/fakeEventSource";
import { Range } from "./Range";
import { RESET_COLUMN_WIDTH, standingOf, Users } from "./Users";
import { Wargames } from "./Wargames";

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
    expect(page.container.querySelector(".badge, .avatar")).toBeNull();
    expect([...page.container.querySelectorAll("tbody tr")].map((row) => row.querySelectorAll("td")[2]?.textContent)).toContain(t("users.role.staff"));
  });

  it("holds the password column at one width, so a shown temporary password moves no other column", async () => {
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

  it("deletes an approved or disabled account after a second press that warns it cannot be undone, but never the signed-in one (user-orders #128)", async () => {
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
    expect(page.container.textContent).toContain(t("users.delete_warning"));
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
  it("shows the problem list only once the wargames are read, under the wargame's screen name and never its internal id", async () => {
    let answerWargames: (() => void) | undefined;
    const seen: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/staff/problems/") return json([{ id: 4, wargame: "w1", title: "Search", side: "defence", published: true }]);
      if (url === "/api/staff/wargames/") {
        await new Promise<void>((done) => { answerWargames = done; });
        return json([{ id: "w1", name: "First wargame" }]);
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
    expect(page.container.textContent).toContain("w1 First wargame");
    expect(seen.some((text) => /\bw1\b|First wargame/.test(text.replaceAll("w1 First wargame", "")))).toBe(false);
  });
});

describe("Wargames", () => {
  it("sets how many ranges a wargame keeps ready and shows the slots and what the kept ranges take", async () => {
    const put = vi.fn();
    let places = { slots: 4, in_use: 1, most_kept_ready: 3, kept_ready: 0, vcpus: 0, ram_mb: 0 };
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (init?.method === "PUT" && url === "/api/staff/wargames/w1/ready-ranges/") {
        put(JSON.parse(String(init.body)));
        places = { slots: 4, in_use: 2, most_kept_ready: 3, kept_ready: 1, vcpus: 4, ram_mb: 8192 };
        return json(places);
      }
      if (url === "/api/staff/range/places/") return json(places);
      if (url.startsWith("/api/staff/wargames/")) return json([{ id: "w1", name: "게시판", ready_ranges: places.kept_ready, version: null, passed_version: 1 }]);
      return json([]);
    }));
    const page = render(<Wargames params={{}} />);
    await vi.waitFor(() => expect(page.container.textContent).toContain(t("staff.ready.slots", { slots: 4, in_use: 1 })));
    expect(page.container.textContent).not.toContain(t("staff.ready.size", { count: 0, vcpus: 0, ram: 0 }));
    const count = page.container.querySelector<HTMLInputElement>("input[aria-label=w1]")!;
    fireEvent.input(count, { target: { value: "1" } });
    const apply = [...page.container.querySelectorAll("button")].find((button) => button.textContent === t("staff.ready.apply"))!;
    fireEvent.click(apply);
    await vi.waitFor(() => expect(put).toHaveBeenCalledWith({ count: 1 }));
    await vi.waitFor(() => expect(page.container.textContent).toContain(t("staff.ready.size", { count: 1, vcpus: 4, ram: 8 })));
  });

  it("names a refused import's field in Korean before its line, never by the document's path", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (init?.method === "POST" && String(input).startsWith("/api/staff/wargames/import/")) {
        return new Response(JSON.stringify({ errors: [{ path: "document.objectives[0].key", code: "not_a_key" }] }), { status: 400, headers: { "Content-Type": "application/json" } });
      }
      return json([]);
    }));
    const page = render(<Wargames params={{}} />);
    const pick = page.container.querySelector<HTMLInputElement>("input[type=file]")!;
    Object.defineProperty(pick, "files", { value: [new File([JSON.stringify({ wargame: {}, document: {} })], "w.json", { type: "application/json" })] });
    fireEvent.change(pick);
    await vi.waitFor(() => expect(page.container.querySelector(".error-list")).not.toBeNull());
    expect(page.container.querySelector(".error-list")!.textContent)
      .toBe(`${t("staff.field.nth", { field: t("staff.wargame.objectives"), n: 1 })} ${t("error.not_a_key")}`);
  });
});

describe("Postures", () => {
  const FILES = ["/etc/crs/crs-setup.conf", "/etc/crs/rules/before-crs.conf", "/etc/defence/http.conf"];
  const RULE = "alert http any any -> any any (msg:\"probe\"; sid:1;)";
  const stored = [
    { id: 1, wargame: "w1", name: "baseline", suricata_rules: `${RULE}\n${RULE}`, waf_files: { "/etc/crs/crs-setup.conf": "one\ntwo\n" } },
    { id: 2, wargame: "w1", name: "stock", suricata_rules: "", waf_files: {} },
    { id: 3, wargame: "w1", name: "posture for Acceptance w1", suricata_rules: "", waf_files: {} },
  ];

  function serve(): void {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/staff/wargames/") return json([{ id: "w1", name: "First wargame", title: "Brief title", waf_files: FILES, objectives: [] }]);
      if (url === "/api/staff/postures/") return json(stored);
      const one = new RegExp("^/api/staff/postures/(\\d+)/$").exec(url);
      if (one) return json(stored.find((posture) => posture.id === Number(one[1])));
      return new Promise<Response>(() => undefined);
    }));
  }

  function at(path: string) {
    history.replaceState(null, "", path);
    return render(<Postures params={{}} />);
  }

  afterEach(() => history.replaceState(null, "", "/"));

  it("lists every kept posture across the page with its IDS rule count and changed WAF files, under its 추가 button alone", async () => {
    serve();
    const page = at("/staff/postures");
    await vi.waitFor(() => expect(page.container.querySelectorAll("tbody tr")).toHaveLength(2));
    const rows = [...page.container.querySelectorAll("tbody tr")].map((row) => [...row.querySelectorAll("td")].map((cell) => cell.textContent));
    expect(rows).toEqual([
      ["baseline", "w1 First wargame", "2", "crs-setup.conf"],
      ["stock", "w1 First wargame", "", ""],
    ]);
    expect(page.container.querySelector("section")!.textContent).toBe(t("staff.postures.new"));
    expect(page.container.querySelector("h1, h2.section-title-lg")).toBeNull();
    expect(page.container.querySelector(".split")).toBeNull();
  });

  it("opens one posture across the page with its fields first, every WAF file listed, and save at the end", async () => {
    serve();
    const page = at("/staff/postures?id=1");
    expect([...page.container.querySelectorAll(".topnav-crumbs span, .topnav-crumbs a")].every((crumb) => crumb.textContent?.trim())).toBe(true);
    await vi.waitFor(() => expect(page.container.querySelectorAll(".file-choice")).toHaveLength(3));
    const names = [...page.container.querySelectorAll(".file-choice")].map((choice) => choice.textContent);
    expect(names).toEqual(["crs-setup.conf", "before-crs.conf", "http.conf"]);
    expect(page.container.querySelector(".editor-head")).toBeNull();
    expect(page.container.querySelectorAll(".editor-band .badge")).toHaveLength(0);
    const name = page.container.querySelector("input")!;
    const save = [...page.container.querySelectorAll("button")].find((button) => button.textContent === t("staff.save"))!;
    const list = page.container.querySelector(".file-choices")!;
    expect(name.compareDocumentPosition(save) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(list.compareDocumentPosition(save) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(page.container.querySelector(".topnav-crumbs [aria-current]")!.textContent).toBe("baseline");
    fireEvent.click(page.container.querySelectorAll(".file-choice")[2]!);
    expect(page.container.textContent).toContain("/etc/defence/http.conf");
  });

  it("saves with the revision it read and shows a stale revision with a reload", async () => {
    const sent: { method: string; body: unknown }[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (init?.method === "PUT") {
        sent.push({ method: "PUT", body: JSON.parse(String(init.body)) });
        return new Response(JSON.stringify({ errors: [{ path: "", code: "stale_revision", params: { current_revision: 4 } }] }),
          { status: 409, headers: { "Content-Type": "application/json" } });
      }
      if (url === "/api/staff/wargames/") return json([{ id: "w1", title: "Brief title", waf_files: FILES, objectives: [] }]);
      if (url === "/api/auth/csrf/") return json({});
      if (url === "/api/staff/postures/1/") return json({ ...stored[0], revision: 3 });
      return new Promise<Response>(() => undefined);
    }));
    const page = at("/staff/postures?id=1");
    await vi.waitFor(() => expect(page.container.querySelector("input")!.value).toBe("baseline"));
    fireEvent.input(page.container.querySelector("input")!, { target: { value: "baseline 2" } });
    fireEvent.click([...page.container.querySelectorAll("button")].find((button) => button.textContent === t("staff.save"))!);

    await vi.waitFor(() => expect(page.container.textContent).toContain(t("staff.posture.stale")));
    expect((sent[0]!.body as { base_revision: number }).base_revision).toBe(3);
    expect([...page.container.querySelectorAll("button")].filter((button) => button.textContent === t("common.reload"))).toHaveLength(1);
  });

  it("starts a copy with the source's rules and files and an empty name", async () => {
    serve();
    const page = at("/staff/postures?id=new&from=1");
    await vi.waitFor(() => expect(page.container.querySelector("textarea")?.value).toBe(`${RULE}\n${RULE}`));
    expect(page.container.querySelector("input")!.value).toBe("");
    expect(page.container.textContent).toContain(t("staff.posture.new_title"));
    expect(page.container.textContent).toContain(t("staff.posture.unsaved"));
  });
});

describe("Range", () => {
  it("says the servers are being read while the pool has not answered, instead of a bare dash", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/staff/range/pool/") return new Promise<Response>(() => undefined);
      if (url === "/api/staff/range/") {
        return json({ slots: [{ slot: 1, wargame: "w1", allocation: 7, refill: { state: "idle", reason: "" } }] });
      }
      if (url === "/api/staff/wargames/") return json([]);
      return new Promise<Response>(() => undefined);
    }));
    const page = render(<Range params={{}} />);
    await vi.waitFor(() => expect(page.container.textContent).toContain(t("range.servers_reading")));
  });


  it("shows the pool's refusal beside the slots it could still read", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/staff/range/pool/") {
        return new Response(JSON.stringify({ errors: [{ path: "", code: "range_unavailable", params: { retry_after: 5 } }] }),
          { status: 503, headers: { "Content-Type": "application/json" } });
      }
      if (url === "/api/staff/range/") {
        return json({ slots: [{ slot: 1, wargame: "w1", allocation: 7, refill: { state: "idle", reason: "" } }] });
      }
      if (url === "/api/staff/wargames/") return json([]);
      return new Promise<Response>(() => undefined);
    }));
    const page = render(<Range params={{}} />);
    await vi.waitFor(() => expect(page.container.textContent).toContain(t("error.range_unavailable")));
    expect(page.container.textContent).toContain(t("allocation.name", { allocation: 7 }));
    expect(page.container.textContent).not.toContain(t("range.servers_reading"));
  });

  it("links a slot's allocation to its range page", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/staff/range/") {
        return json({ slots: [{ slot: 1, wargame: "w1", allocation: 895, refill: { state: "idle", reason: "" } }] });
      }
      if (url === "/api/staff/wargames/") return json([]);
      return new Promise<Response>(() => undefined);
    }));
    const page = render(<Range params={{}} />);
    await vi.waitFor(() => expect(page.container.textContent).toContain(t("allocation.name", { allocation: 895 })));
    const link = [...page.container.querySelectorAll("a")].find((one) => one.textContent === t("allocation.name", { allocation: 895 }));
    expect(link?.getAttribute("href")).toBe("/allocations/895");
  });

  it.each([
    ["empty", "/api/staff/range/pool/"],
    ["leftovers", "/api/staff/range/leftovers/"],
    ["fabric_remove", "/api/staff/range/fabric/"],
  ] as const)("asks before %s and sends its DELETE only when the operator says yes", async (operation, path) => {
    const deletes: string[] = [];
    document.cookie = "cr_csrf=token";
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (init?.method === "DELETE") {
        deletes.push(url);
        return url === "/api/staff/range/fabric/" ? new Response(null, { status: 204 }) : json({ slots: [] });
      }
      if (url === "/api/staff/range/") return json({ slots: [] });
      if (url === "/api/staff/range/pool/") return json({ slots: [] });
      if (url === "/api/staff/range/fabric/") return json({ clean: true, present: [], created: [] });
      if (url === "/api/staff/wargames/") return json([]);
      return new Promise<Response>(() => undefined);
    }));
    const answers = [false, true];
    const asked = vi.fn(() => answers.shift()!);
    vi.stubGlobal("confirm", asked);
    const page = render(<Range params={{}} />);
    const button = () => [...page.container.querySelectorAll("button")].find((one) => one.textContent === t(`range.op.${operation}`)) as HTMLButtonElement;
    await vi.waitFor(() => expect(button()).toBeTruthy());
    fireEvent.click(button());
    await vi.waitFor(() => expect(asked).toHaveBeenCalledTimes(1));
    await new Promise((done) => setTimeout(done, 20));
    expect(deletes).toEqual([]);
    fireEvent.click(button());
    await vi.waitFor(() => expect(deletes).toEqual([path]));
    expect(asked).toHaveBeenCalledTimes(2);
    expect(asked).toHaveBeenLastCalledWith(t(`range.confirm.${operation}`));
  });

  it("reads the slots again each time the range stream says a slot or an allocation changed, and not on a timer", async () => {
    const slots = [{ slot: 1, wargame: "w1", allocation: null, refill: { state: "running", reason: "" } }];
    let rangeReads = 0;
    let poolReads = 0;
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval", "Date"] });
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/staff/range/") {
        rangeReads += 1;
        return json({ slots });
      }
      if (url === "/api/staff/range/pool/") {
        poolReads += 1;
        return json({ slots: [] });
      }
      if (url === "/api/staff/wargames/") return json([]);
      return new Promise<Response>(() => undefined);
    }));
    try {
      const page = render(<Range params={{}} />);
      await vi.advanceTimersByTimeAsync(500);
      const [rangeBefore, poolBefore] = [rangeReads, poolReads];
      await vi.advanceTimersByTimeAsync(60_000);
      expect([rangeReads, poolReads]).toEqual([rangeBefore, poolBefore]);
      expect(rangeBefore).toBe(1);
      expect(FakeEventSource.liveAt("/api/staff/range/stream/")).toBeTruthy();
      slots[0]!.refill.state = "idle";
      sayOn("/api/staff/range/stream/", { settled: false });
      await vi.advanceTimersByTimeAsync(500);
      expect([rangeReads, poolReads]).toEqual([2, poolBefore + 1]);
      await vi.advanceTimersByTimeAsync(60_000);
      expect(rangeReads).toBe(2);
      page.unmount();
      expect(FakeEventSource.at("/api/staff/range/stream/").every((one) => one.closed)).toBe(true);
    } finally {
      vi.useRealTimers();
      FakeEventSource.opened.length = 0;
    }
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
