import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { t } from "../strings";
import { UNRECORDED_REREAD_MS } from "./RuleVersions";
import { Waf } from "./Waf";

const SETUP = "/etc/waf/crs-setup.conf";
const HTTP = "/etc/waf/http.conf";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

interface Served {
  files: Record<string, string>;
  version: number;
  recorded: boolean;
  checked: boolean;
  tested: number | null;
  hold: boolean;
}

function serveWaf(served: Served) {
  const reads: Array<() => void> = [];
  let readCount = 0;
  const reply = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
  const wafRead = () => reply({
    files: Object.entries(served.files).map(([path, text]) => ({ path, text })),
    sha: "9be1c04f7a3d2e58aa", version: served.version, recorded: served.recorded, tested: served.tested, rule_engine: "DetectionOnly", checked: served.checked,
  });
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (init?.method === "POST" && url.endsWith("/waf/test/")) {
      return reply({ test: 21, ok: true, passed: true, failed_benign: [], untested_benign: [], errors: [], cases: [], untested: [], against_applied: [] });
    }
    if (init?.method === "POST" && url.endsWith("/waf/apply/")) {
      served.files = { ...served.files, ...(JSON.parse(String(init.body)) as { files: Record<string, string> }).files };
      served.version += 1;
      served.recorded = true;
      served.tested = 21;
      return reply({ version: served.version, applied_at: "2026-12-04T10:05:00Z", same_as_tested: true, sha: "c0ffee00c0ffee00aa" });
    }
    if (init?.method === "POST") return reply({ ok: true, errors: [] });
    if (url.includes("/events/")) return reply({ events: [], next: 0 });
    if (url.endsWith("/waf/versions/")) return reply([{ version: served.version, applied_at: "2026-12-04T10:00:00Z", tested: null, same_as_tested: false, sha: "9be1c04f7a3d2e58aa", source: "terminal" }]);
    if (url.endsWith("/defence/waf/")) {
      readCount += 1;
      if (served.hold) return new Promise<Response>((resolve) => reads.push(() => resolve(wafRead())));
      return wafRead();
    }
    if (/\/waf\/versions\/\d+\/$/.test(url)) return wafRead();
    return reply({ phase: "running" });
  }));
  return { reads, readCount: () => readCount };
}

async function until(done: () => boolean): Promise<void> {
  for (let waited = 0; !done(); waited += 50) {
    if (waited > 3000) throw new Error("not reached in 3 s");
    await new Promise((resolve) => setTimeout(resolve, 50));
  }
}

function testButton(): HTMLButtonElement {
  expect(screen.queryByRole("button", { name: "읽는 중" })).toBeNull();
  return screen.getByRole("button", { name: t("rules.test") }) as HTMLButtonElement;
}

describe("WAF test button through a terminal change and an apply", () => {
  it("stays ready while the server checks the files, while the pane re-reads them, and after an apply", async () => {
    document.cookie = "cr_csrf=token";
    localStorage.clear();
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    const served: Served = { files: { [SETUP]: "deny all;\n", [HTTP]: "" }, version: 2, recorded: false, checked: false, tested: null, hold: false };
    const server = serveWaf(served);
    render(<Waf round={42} side="defence" placement="main" />);

    await screen.findByLabelText("crs-setup.conf");
    expect(testButton().disabled).toBe(false);

    served.checked = true;
    const before = server.readCount();
    await until(() => server.readCount() > before);
    expect(testButton().disabled).toBe(false);

    served.hold = true;
    await vi.advanceTimersByTimeAsync(UNRECORDED_REREAD_MS);
    await until(() => server.reads.length === 1);
    expect(testButton().disabled).toBe(false);
    served.hold = false;
    server.reads.splice(0).forEach((land) => land());

    fireEvent.input(screen.getByLabelText("crs-setup.conf"), { target: { value: "deny 203.0.113.7;\n" } });
    expect(testButton().disabled).toBe(false);
    fireEvent.click(testButton());
    await waitFor(() => expect((screen.getByRole("button", { name: t("rules.apply") }) as HTMLButtonElement).disabled).toBe(false));

    served.hold = true;
    fireEvent.click(screen.getByRole("button", { name: t("rules.apply") }));
    await until(() => server.reads.length > 0);
    expect(screen.queryByText("읽는 중")).toBeNull();
    testButton();
    served.hold = false;
    server.reads.splice(0).forEach((land) => land());

    fireEvent.input(await screen.findByLabelText("crs-setup.conf"), { target: { value: "deny 203.0.113.8;\n" } });
    expect(testButton().disabled).toBe(false);
  });
});
