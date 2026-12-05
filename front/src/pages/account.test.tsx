import { cleanup, render, screen, waitFor } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { t } from "../strings";
import { Access } from "./Access";
import { Password } from "./Password";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("the account pages", () => {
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
