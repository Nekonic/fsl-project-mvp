import { cleanup, render, screen, waitFor } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ShellFrame } from "./panes/Terminal";
import { t } from "./strings";
import { useResource } from "./api/hooks";
import { useEndReasonHeard } from "./console/roundOver";
import { rememberedEndReason } from "./roundMemory";
import { Access } from "./pages/Access";
import { Password } from "./pages/Password";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("while the terminal connects (review r51 U6)", () => {
  it("counts the seconds on the connecting line", async () => {
    render(<ShellFrame src="about:blank" title="kali" />);
    expect(screen.getByRole("status").textContent).toBe(t("terminal.connecting", { seconds: 0 }));
    await waitFor(() => expect(screen.getByRole("status").textContent).toBe(t("terminal.connecting", { seconds: 1 })), { timeout: 3_000 });
  });
});

describe("one round read for every reader (review r51 U7)", () => {
  const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });

  it("gives a newer read of a round to every reader of it, not only the one that asked", async () => {
    let phase = "starting";
    vi.stubGlobal("fetch", vi.fn(async () => json({ round: 5102, phase })));
    let reloadFirst = () => undefined as void;
    function First() {
      const read = useResource("/api/rounds/{round_id}/", { params: { round_id: 5102 } });
      reloadFirst = read.reload;
      return <p data-testid="first">{read.data?.phase}</p>;
    }
    function Second() {
      const read = useResource("/api/rounds/{round_id}/", { params: { round_id: 5102 } });
      return <p data-testid="second">{read.data?.phase}</p>;
    }
    render(<><First /><Second /></>);
    await waitFor(() => expect(screen.getByTestId("second").textContent).toBe("starting"));
    phase = "running";
    reloadFirst();
    await waitFor(() => expect(screen.getByTestId("second").textContent).toBe("running"));
  });

  it("knows the end reason from the round.ending event, before the round has ended", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => (String(input).includes("/events/")
      ? json({ events: [{ seq: 1, kind: "round.ending", at: "2026-12-04T07:00:00Z", body: { reason: "forfeit_attack" } }], next: 1 })
      : json({}))));
    function Hears() {
      useEndReasonHeard(5103);
      return null;
    }
    render(<Hears />);
    await waitFor(() => expect(rememberedEndReason(5103)).toBe("forfeit_attack"));
  });
});

describe("the account pages (review r51 U9)", () => {
  const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });

  it("gives the password page a breadcrumb like every other page", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json({})));
    render(<Password params={{}} />);
    await waitFor(() => expect(document.querySelector(".topnav-crumbs")?.textContent).toContain(t("page.password")));
  });

  it("leaves no empty body under the VPN card's head while there is no profile", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => json(String(input).includes("/api/rounds/") ? [] : null)));
    render(<Access params={{}} />);
    await waitFor(() => expect(screen.getByText(t("access.vpn.issue"))).toBeTruthy());
    await waitFor(() => expect(document.querySelector(".loading")).toBeNull());
    const head = document.querySelector(".card-pad > .card-head");
    expect(head?.nextElementSibling ?? null).toBeNull();
  });
});
