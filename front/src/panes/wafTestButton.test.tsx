import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { t } from "../strings";
import { benchDisabled } from "./RuleBench";
import { UNRECORDED_REREAD_MS } from "./RuleVersions";
import { IdsRules } from "./IdsRules";
import { Waf } from "./Waf";

const SETUP = "/etc/waf/crs-setup.conf";
const HTTP = "/etc/waf/http.conf";
const PASSING_TEST = 21;

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("the one table every rule pane button reads its disabled state from", () => {
  type Row = [boolean, boolean, boolean, boolean, boolean, { check: boolean; test: boolean; apply: boolean }];
  const rows: Row[] = [
    [true, false, false, false, false, { check: false, test: false, apply: true }],
    [true, false, false, false, true, { check: false, test: false, apply: true }],
    [true, false, false, true, false, { check: false, test: false, apply: true }],
    [true, false, false, true, true, { check: false, test: false, apply: false }],
    [true, true, false, false, false, { check: true, test: true, apply: true }],
    [true, true, false, true, true, { check: true, test: true, apply: true }],
    [true, false, true, true, true, { check: false, test: false, apply: true }],
    [true, false, true, false, false, { check: false, test: false, apply: true }],
    [false, false, false, false, false, { check: true, test: true, apply: true }],
    [false, false, false, true, true, { check: true, test: true, apply: true }],
    [false, true, true, true, true, { check: true, test: true, apply: true }],
  ];
  it.each(rows)("round running %s, in flight %s, new live version being read %s, shown content passed %s, differs from live %s",
    (running, inFlight, liveBeingRead, passed, differsFromLive, disabled) => {
      expect(benchDisabled({ running, inFlight, liveBeingRead, passed, differsFromLive })).toEqual(disabled);
    });
});

interface Served {
  files: Record<string, string>;
  version: number;
  recorded: boolean;
  checked: boolean;
  tested: number | null;
}

type Held = "read" | "test" | "apply";

function serveWaf(served: Served, phase = "running") {
  const holding = new Set<Held>();
  const waiting: Array<{ what: Held; land: () => void }> = [];
  let readCount = 0;
  const reply = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
  const later = (what: Held, answer: () => Response): Promise<Response> | Response => {
    if (!holding.has(what)) return answer();
    return new Promise<Response>((resolve) => waiting.push({ what, land: () => resolve(answer()) }));
  };
  const wafRead = () => reply({
    files: Object.entries(served.files).map(([path, text]) => ({ path, text })),
    sha: "9be1c04f7a3d2e58aa", version: served.version, recorded: served.recorded, tested: served.tested, rule_engine: "DetectionOnly", checked: served.checked,
  });
  const passing = { test: PASSING_TEST, ok: true, passed: true, running: false, failed_benign: [], untested_benign: [], errors: [], cases: [], untested: [], against_applied: [] };
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (init?.method === "POST" && url.endsWith("/waf/test/")) {
      return later("test", () => {
        if (!Object.keys((JSON.parse(String(init.body)) as { files: Record<string, string> }).files).length) served.tested = PASSING_TEST;
        return reply(passing);
      });
    }
    if (init?.method === "POST" && url.endsWith("/waf/apply/")) {
      return later("apply", () => {
        served.files = { ...served.files, ...(JSON.parse(String(init.body)) as { files: Record<string, string> }).files };
        served.version += 1;
        served.recorded = true;
        served.tested = PASSING_TEST;
        return reply({ version: served.version, applied_at: "2026-12-04T10:05:00Z", same_as_tested: true, sha: "c0ffee00c0ffee00aa" });
      });
    }
    if (init?.method === "POST") return reply({ ok: true, errors: [] });
    if (url.includes("/events/")) return reply({ events: [], next: 0 });
    if (/\/waf\/tests\/\d+\/$/.test(url)) return reply(passing);
    if (url.endsWith("/waf/versions/")) return reply([{ version: served.version, applied_at: "2026-12-04T10:00:00Z", tested: null, same_as_tested: false, sha: "9be1c04f7a3d2e58aa", source: "terminal" }]);
    if (url.endsWith("/defence/waf/")) {
      readCount += 1;
      return later("read", wafRead);
    }
    if (/\/waf\/versions\/\d+\/$/.test(url)) return wafRead();
    return reply({ phase });
  }));
  return {
    hold: (what: Held) => holding.add(what),
    land: (what: Held) => {
      holding.delete(what);
      for (const one of waiting.filter((held) => held.what === what)) {
        waiting.splice(waiting.indexOf(one), 1);
        one.land();
      }
    },
    waitingFor: (what: Held) => waiting.filter((held) => held.what === what).length,
    readCount: () => readCount,
  };
}

async function until(done: () => boolean): Promise<void> {
  for (let waited = 0; !done(); waited += 50) {
    if (waited > 3000) throw new Error("not reached in 3 s");
    await new Promise((resolve) => setTimeout(resolve, 50));
  }
}

async function rereadUntilAsked(server: { waitingFor: (what: "read") => number }): Promise<void> {
  for (let tries = 0; server.waitingFor("read") === 0; tries += 1) {
    if (tries > 5) throw new Error("the pane did not re-read");
    await vi.advanceTimersByTimeAsync(UNRECORDED_REREAD_MS);
    await new Promise((resolve) => setTimeout(resolve, 50));
  }
}

function button(key: "rules.check" | "rules.test" | "rules.apply"): HTMLButtonElement {
  return screen.getAllByRole("button").find((one) => one.textContent === t(key) || (key === "rules.apply" && one.textContent?.startsWith("적용"))) as HTMLButtonElement;
}

function buttons(): { check: boolean; test: boolean; apply: boolean } {
  return { check: button("rules.check").disabled, test: button("rules.test").disabled, apply: button("rules.apply").disabled };
}

const READY = { check: false, test: false, apply: true };
const APPLICABLE = { check: false, test: false, apply: false };
const IN_FLIGHT = { check: true, test: true, apply: true };
const OFF = IN_FLIGHT;

describe("WAF pane buttons through start, mount, terminal change, test pass and apply", () => {
  it("disables a button only by the table's three conditions", async () => {
    document.cookie = "cr_csrf=token";
    localStorage.clear();
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    const served: Served = { files: { [SETUP]: "engine detect\n", [HTTP]: "" }, version: 1, recorded: true, checked: false, tested: null };
    const server = serveWaf(served);

    server.hold("read");
    render(<Waf round={42} side="defence" placement="main" />);
    await until(() => server.waitingFor("read") === 1);
    await waitFor(() => expect(buttons()).toEqual(READY));
    server.land("read");
    await screen.findByLabelText("crs-setup.conf");
    expect(buttons()).toEqual(READY);

    served.checked = true;
    const before = server.readCount();
    await until(() => server.readCount() > before);
    expect(buttons()).toEqual(READY);

    served.files = { ...served.files, [SETUP]: "engine on\n" };
    served.recorded = false;
    cleanup();
    server.hold("read");
    render(<Waf round={42} side="defence" placement="main" />);
    await until(() => server.waitingFor("read") === 1);
    await waitFor(() => expect(buttons()).toEqual(READY));
    server.land("read");
    await waitFor(() => expect(screen.getByLabelText("crs-setup.conf")).toHaveProperty("value", "engine on\n"));
    expect(buttons()).toEqual(READY);

    server.hold("test");
    fireEvent.click(button("rules.test"));
    await waitFor(() => expect(buttons()).toEqual(IN_FLIGHT));
    server.land("test");
    await waitFor(() => expect(buttons()).toEqual(APPLICABLE));

    server.hold("read");
    await rereadUntilAsked(server);
    expect(buttons()).toEqual(APPLICABLE);
    server.land("read");
    await until(() => server.readCount() > 0 && server.waitingFor("read") === 0);
    await new Promise((resolve) => setTimeout(resolve, 100));
    expect(buttons()).toEqual(APPLICABLE);

    server.hold("apply");
    server.hold("read");
    fireEvent.click(button("rules.apply"));
    await waitFor(() => expect(buttons()).toEqual(IN_FLIGHT));
    server.land("apply");
    await until(() => server.waitingFor("read") > 0);
    await waitFor(() => expect(buttons()).toEqual(READY));
    server.land("read");
    await waitFor(() => expect(served.recorded).toBe(true));
    await new Promise((resolve) => setTimeout(resolve, 100));
    expect(buttons()).toEqual(READY);

    fireEvent.input(await screen.findByLabelText("crs-setup.conf"), { target: { value: "engine on\nallow 203.0.113.7;\n" } });
    expect(buttons()).toEqual(READY);
    fireEvent.click(button("rules.test"));
    await waitFor(() => expect(buttons()).toEqual(APPLICABLE));

    cleanup();
    server.hold("read");
    render(<Waf round={42} side="defence" placement="main" />);
    await until(() => server.waitingFor("read") === 1);
    await waitFor(() => expect(buttons()).toEqual(READY));
    server.land("read");
    await screen.findByLabelText("crs-setup.conf");
    await waitFor(() => expect(buttons()).toEqual(APPLICABLE));
  });
});

describe("WAF and IDS panes before the round starts", () => {
  it("keeps every button off and says nothing about the starting rules", async () => {
    document.cookie = "cr_csrf=token";
    localStorage.clear();
    const served: Served = { files: { [SETUP]: "engine detect\n", [HTTP]: "" }, version: 0, recorded: false, checked: true, tested: null };
    serveWaf(served, "created");
    render(<Waf round={43} side="defence" placement="main" />);
    await screen.findByLabelText("crs-setup.conf");
    await new Promise((resolve) => setTimeout(resolve, 100));
    expect(buttons()).toEqual(OFF);
    expect(document.body.textContent).not.toContain(t("waf.not_running"));
  });

  it("shows the IDS rules with the test button off and no warning", async () => {
    const reply = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/events/")) return reply({ events: [], next: 0 });
      if (url.endsWith("/ids/rules/versions/")) return reply([]);
      if (url.endsWith("/ids/rules/")) return reply({ text: "alert http any any -> any any (sid:1;)\n", path: "/etc/suricata/rules/local.rules", version: 0, recorded: false, tested: null });
      return reply({ phase: "created" });
    }));
    render(<IdsRules round={45} side="defence" placement="main" />);
    await screen.findByText("/etc/suricata/rules/local.rules");
    await new Promise((resolve) => setTimeout(resolve, 100));
    expect(button("rules.test").disabled).toBe(true);
    for (const key of ["ids.not_running", "ids.not_running.failed", "ids.not_running.untested"] as const) expect(document.body.textContent).not.toContain(t(key));
  });
});

describe("WAF pane right after apply", () => {
  it("keeps apply off while the new live version is read, even when a read lands before the version is recorded", async () => {
    document.cookie = "cr_csrf=token";
    localStorage.clear();
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    const served: Served = { files: { [SETUP]: "engine detect\n", [HTTP]: "" }, version: 1, recorded: true, checked: true, tested: null };
    const server = serveWaf(served);
    render(<Waf round={44} side="defence" placement="main" />);
    fireEvent.input(await screen.findByLabelText("crs-setup.conf"), { target: { value: "engine on\n" } });
    await waitFor(() => expect(buttons()).toEqual(READY));
    fireEvent.click(button("rules.test"));
    await waitFor(() => expect(buttons()).toEqual(APPLICABLE));

    server.hold("read");
    fireEvent.click(button("rules.apply"));
    await until(() => server.waitingFor("read") > 0);
    served.recorded = false;
    server.land("read");
    await until(() => server.waitingFor("read") === 0);
    await new Promise((resolve) => setTimeout(resolve, 100));
    expect(buttons()).toEqual(READY);

    served.recorded = true;
    await vi.advanceTimersByTimeAsync(UNRECORDED_REREAD_MS);
    await new Promise((resolve) => setTimeout(resolve, 100));
    expect(buttons()).toEqual(READY);
  });
});
