import { cleanup, render } from "@testing-library/preact";
import { afterEach, describe, expect, it } from "vitest";
import { t } from "../strings";
import { lootOf, SubmissionRow } from "./Loot";

afterEach(() => {
  cleanup();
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

  it("names what fell beside the lost mark", () => {
    const row = render(<SubmissionRow submission={{ at: "2026-01-01T00:00:00Z", lost: true, objectives: ["Board admin account"] }} />);
    expect(row.container.textContent).toContain("Board admin account");
    expect(row.container.textContent).toContain(t("objective.lost"));
    expect(row.container.textContent).not.toContain(t("loot.no_match"));
  });
});
