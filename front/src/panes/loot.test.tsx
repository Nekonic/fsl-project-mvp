import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { t } from "../strings";
import { Loot, lootOf, SubmissionRow, submissionLines } from "./Loot";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const running = { phase: "running", ends_at: null, end_reason: null, remaining: { left: 3, origin: null }, origins: [] };

describe("loot box", () => {
  it("empties the box on a refused submission too and keeps the refusal beside it (user-orders #100)", async () => {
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

  it("clears what was submitted once the platform has taken it", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/attack/loot/") && init?.method === "POST") return json({ lost: true, matched: 1, objective: { key: "a", name: "A" }, objectives: [{ key: "a", name: "A" }] });
      if (url.endsWith("/attack/state/")) return json(running);
      return json({ events: [], next: 0 });
    }));
    render(<Loot round={93} side="attack" placement="main" />);
    const box = await screen.findByLabelText(t("pane.loot")) as HTMLTextAreaElement;
    await waitFor(() => expect(box.disabled).toBe(false));
    fireEvent.input(box, { target: { value: `{"admin": "h1"}` } });
    fireEvent.click(screen.getByText(t("loot.submit")));
    await waitFor(() => expect(box.value).toBe(""));
  });

  it("says a pasted table with no username and hash columns is not an account table (review r51 U4)", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/attack/loot/") && init?.method === "POST") return json({ errors: [{ path: "value", code: "loot_not_accounts" }] }, 400);
      if (url.endsWith("/attack/state/")) return json(running);
      return json({ events: [], next: 0 });
    }));
    render(<Loot round={95} side="attack" placement="main" />);
    const box = await screen.findByLabelText(t("pane.loot")) as HTMLTextAreaElement;
    await waitFor(() => expect(box.disabled).toBe(false));
    fireEvent.input(box, { target: { value: "| author | title |\n|---|---|\n| minseo | one |" } });
    fireEvent.click(screen.getByText(t("loot.submit")));
    await waitFor(() => expect(screen.getByText(t("error.loot_not_accounts"))).toBeTruthy());
    expect(document.body.textContent).not.toContain("minseo");
    expect(screen.queryByText(t("error.loot_format"))).toBeNull();
  });

  it("empties the box when the paste is not a shape it reads, and says so", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/attack/state/")) return json(running);
      return json({ events: [], next: 0 });
    }));
    render(<Loot round={94} side="attack" placement="main" />);
    const box = await screen.findByLabelText(t("pane.loot")) as HTMLTextAreaElement;
    await waitFor(() => expect(box.disabled).toBe(false));
    fireEvent.input(box, { target: { value: "[]" } });
    fireEvent.click(screen.getByText(t("loot.submit")));
    await waitFor(() => expect(screen.getByText(t("error.loot_format"))).toBeTruthy());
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

describe("loot refused for blank usernames (review r36 A4)", () => {
  it("names the field that is blank and how many rows", () => {
    render(<SubmissionRow submission={{ at: "2026-01-01T00:00:00Z", lost: false, objectives: [], matched: 0, refused: "blank_usernames", blankUsernames: 3, rows: [] }} />);
    expect(screen.getByText(t("r37.loot.blank_usernames", { count: 3 }))).toBeTruthy();
  });
});

describe("loot format", () => {
  it("reads the three accepted shapes", () => {
    expect(lootOf(`{"admin": "h1"}`)).toEqual({ admin: "h1" });
    expect(lootOf(`[["admin", "h1"]]`)).toEqual([["admin", "h1"]]);
    expect(lootOf(`[{"username": "admin", "hash": "h1"}]`)).toEqual([{ username: "admin", hash: "h1" }]);
  });

  it("sends text that is not JSON as the pasted string, for the platform to read as CSV or the table sqlmap prints", () => {
    const table = "+----------+-----------+\n| username | password  |\n+----------+-----------+\n| admin    | h1        |\n+----------+-----------+";
    expect(lootOf(table)).toBe(table);
    expect(lootOf("user_login,user_pass\nadmin,$P$Bh1\n")).toBe("user_login,user_pass\nadmin,$P$Bh1");
  });

  it("refuses JSON that holds no username and hash pair", () => {
    for (const text of ["7", "[]", "{}", `[["admin"]]`, `[{"name": "admin"}]`, `"admin:h1"`]) expect(lootOf(text)).toBeUndefined();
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

describe("a refused loot paste", () => {
  it("names each row by the field the platform found blank, and counts the rows it left unchecked", () => {
    const lines = submissionLines({
      at: "", lost: false, objectives: [], refused: "blank_usernames",
      checked: [{ username: "", verdict: "blank_username" }, { username: "alice", verdict: "blank_hash" }, { username: "bob", verdict: "unchecked" }, { username: "carol", verdict: "unchecked" }],
    });
    expect(lines).toEqual([t("r38.loot.blank_usernames", { count: 1 }), t("r28.loot.blank_rows", { names: "alice" }), t("r38.loot.unchecked_count", { count: 2 })]);
  });
});
