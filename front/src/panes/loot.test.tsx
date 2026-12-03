import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { t } from "../strings";
import { Loot, lootOf, SubmissionRow } from "./Loot";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const running = { phase: "running", ends_at: null, end_reason: null, remaining: { left: 3, origin: null }, origins: [] };

describe("loot box", () => {
  it("clears what was submitted once the platform has taken it", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/attack/loot/") && init?.method === "POST") return json({ lost: false, matched: 0, objective: null });
      if (url.endsWith("/attack/state/")) return json(running);
      return json({ events: [], next: 0 });
    }));
    render(<Loot round={91} side="attack" placement="main" />);
    const box = await screen.findByLabelText(t("pane.loot")) as HTMLTextAreaElement;
    await waitFor(() => expect(box.disabled).toBe(false));
    fireEvent.input(box, { target: { value: `{"admin": "h1"}` } });
    fireEvent.click(screen.getByText(t("loot.submit")));
    await waitFor(() => expect(screen.getByText(t("r28.loot.wrong_rows", { names: "admin" }))).toBeTruthy());
    expect(box.value).toBe("");
  });

  it("gives each row its result when blank and wrong rows come together", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/attack/loot/") && init?.method === "POST") return json({ lost: false, matched: 0, objective: null, refused: "blank_hashes", blank: 2 });
      if (url.endsWith("/attack/state/")) return json(running);
      return json({ events: [], next: 0 });
    }));
    render(<Loot round={92} side="attack" placement="main" />);
    const box = await screen.findByLabelText(t("pane.loot")) as HTMLTextAreaElement;
    await waitFor(() => expect(box.disabled).toBe(false));
    fireEvent.input(box, { target: { value: `{"admin": "", "bob": "<blank>", "carol": "5f4dcc3b"}` } });
    fireEvent.click(screen.getByText(t("loot.submit")));
    await waitFor(() => expect(screen.getByText(t("r28.loot.blank_rows", { names: "admin, bob" }))).toBeTruthy());
    expect(screen.getByText(t("r28.loot.wrong_rows", { names: "carol" }))).toBeTruthy();
    expect(document.body.textContent).not.toContain(t("r26.loot.blank_hashes", { blank: 2 }));
  });
});

describe("loot format", () => {
  it("reads the three accepted shapes", () => {
    expect(lootOf(`{"admin": "h1"}`)).toEqual({ admin: "h1" });
    expect(lootOf(`[["admin", "h1"]]`)).toEqual([["admin", "h1"]]);
    expect(lootOf(`[{"username": "admin", "hash": "h1"}]`)).toEqual([{ username: "admin", hash: "h1" }]);
  });

  it("reads the CSV sqlmap saves for a dumped table, by its username and password columns", () => {
    const dump = "id,password,username,is_staff\r\n1,pbkdf2_sha256$260000$salt$h1,admin,1\r\n2,\"pbkdf2_sha256$260000$s,2$h2\",alice,0\r\n";
    expect(lootOf(dump)).toEqual([
      { username: "admin", password: "pbkdf2_sha256$260000$salt$h1" },
      { username: "alice", password: "pbkdf2_sha256$260000$s,2$h2" },
    ]);
    expect(lootOf("user_login,user_pass\nadmin,$P$Bh1")).toEqual([{ username: "admin", password: "$P$Bh1" }]);
  });

  it("refuses CSV without both a username and a password column, or with no row under its header", () => {
    for (const text of ["id,username\n1,admin", "username,password", "name,hash\nadmin,h1"]) expect(lootOf(text)).toBeUndefined();
  });

  it("refuses text that is not JSON or holds no username and hash pair", () => {
    for (const text of ["not json", "7", "[]", "{}", `[["admin"]]`, `[{"name": "admin"}]`, `"admin:h1"`]) expect(lootOf(text)).toBeUndefined();
  });
});

describe("loot result row", () => {
  it("says a miss once", () => {
    const row = render(<SubmissionRow submission={{ at: "2026-01-01T00:00:00Z", lost: false, objectives: [] }} />);
    expect(row.container.textContent?.split(t("loot.no_match")).length).toBe(2);
    expect(row.container.textContent).not.toContain(t("objective.lost"));
  });

  it("says the submitted hashes were blank when the platform refused them as blank", () => {
    const row = render(<SubmissionRow submission={{ at: "2026-01-01T00:00:00Z", lost: false, objectives: [], refused: "blank_hashes", blank: 3 }} />);
    expect(row.container.textContent).toContain(t("r26.loot.blank_hashes", { blank: 3 }));
    expect(row.container.textContent).not.toContain(t("loot.no_match"));
  });

  it("names what fell beside the lost mark", () => {
    const row = render(<SubmissionRow submission={{ at: "2026-01-01T00:00:00Z", lost: true, objectives: ["Board admin account"] }} />);
    expect(row.container.textContent).toContain("Board admin account");
    expect(row.container.textContent).toContain(t("objective.lost"));
    expect(row.container.textContent).not.toContain(t("loot.no_match"));
  });
});
