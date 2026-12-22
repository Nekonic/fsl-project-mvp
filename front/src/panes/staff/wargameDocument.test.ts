import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { t } from "../../strings";
import {
  builtWargame, checkFinding, checkLineName, commandOf, commandText, requestOf, requestText, SITE_PORTS, triedEntry, wargameDraftOf,
  type CheckLine, type HttpRequest, type StoredWargame, type WargameDocument,
} from "./wargameDocument";

const EXAMPLES = ["w1", "w2"].map((wargame) => JSON.parse(readFileSync(`../wargames/${wargame}/wargame.json`, "utf-8")) as { wargame: { name: string; lead: string; about: string }; document: WargameDocument });
const ENTRIES = EXAMPLES.flatMap(({ document }) => [...document.benign_requests, ...document.attack_requests]);

describe("the text an example request is edited as", () => {
  const requests = ENTRIES.flatMap(({ request }) => (request ? [request] : []));
  const tools = ENTRIES.filter((entry) => entry.tool);

  it("reads back as the same request, headers and values with & and line breaks included", () => {
    expect(requests.length).toBeGreaterThan(20);
    const own: HttpRequest = { method: "POST", path: "/", headers: { Origin: "https://{site}" }, data: { body: "a && b\n100% sure", "x=y": "1" } };
    for (const request of [...requests, own]) expect(requestOf(requestText(request), request.prefetch)).toEqual({ method: "GET", ...request });
  });

  it("reads back as the same tool run", () => {
    expect(tools.length).toBeGreaterThan(3);
    for (const { tool, args = [] } of [...tools, { tool: "curl", args: ["-H", "X: it's", "a\"b\\c", ""] }]) expect(commandOf(commandText(tool, args))).toEqual({ tool, args });
  });

  it("is tried without the name and the objectives of its row, and without the expected alert while that is still empty", () => {
    expect(triedEntry({ name: "attack-1", title: "Search", expect: "", request: { path: "/" }, objectives: ["admin"] })).toEqual({ title: "Search", request: { path: "/" } });
  });

  it("leaves the example as it was when it is saved", () => {
    for (const example of EXAMPLES) expect(builtWargame(wargameDraftOf({ ...example.wargame, document: example.document } as unknown as StoredWargame))).toEqual(example);
  });
});

describe("what staff type or paste as a request", () => {
  it.each<[string, HttpRequest]>([
    ["post /accounts/login/?next=/\nOrigin: https://{site}\n\nusername=' OR 1=1--&password=x", { method: "POST", path: "/accounts/login/", params: { next: "/" }, headers: { Origin: "https://{site}" }, data: { username: "' OR 1=1--", password: "x" } }],
    ["GET /search/?q=it's 가방", { method: "GET", path: "/search/", params: { q: "it's 가방" } }],
    ["GET /search/?q=it's HTTP/1.1\nHost: w1.range.example.org", { method: "GET", path: "/search/", params: { q: "it's" }, headers: { Host: "w1.range.example.org" } }],
    ["POST /api/ HTTP/2\r\n\r\n{\"a\": 1}", { method: "POST", path: "/api/", json: { a: 1 } }],
    ["POST /api/\n\n[1, 2]", { method: "POST", path: "/api/", json: [1, 2] }],
  ])("%s", (text, request) => expect(requestOf(text)).toEqual(request));

  it("sqlmap --url \"https://{site}/?sort=title\" -p sort --dump", () => {
    expect(commandOf("sqlmap --url \"https://{site}/?sort=title\" -p sort --dump")).toEqual({ tool: "sqlmap", args: ["--url", "https://{site}/?sort=title", "-p", "sort", "--dump"] });
  });
});

it("a wargame's site is offered the ports the platform allows, in its order", () => {
  const declared = /^SITE_PORTS = \(([^)]*)\)/m.exec(readFileSync("../platform/cr/config.py", "utf-8"))![1]!;
  expect(declared.split(",").map(Number).filter(Boolean)).toEqual([...SITE_PORTS]);
});

describe("a line of the check", () => {
  const document = { ...EXAMPLES[0]!.document, objectives: [{ key: "admin", name: "Admin account", judge: "values_account" }], benign_requests: [{ name: "benign-25", request: { path: "/about/" } }] } as WargameDocument;
  const alert = { engine: "ids", rule: "9000001", signature: "Path Traversal Attack", count: 1 };
  const status = t("staff.wargame.check_note.status", { status: 403 });

  it.each<[string, object, boolean, string]>([
    ["answered", { status: 403, expected_status: 200 }, false, `${status}, ${t("staff.wargame.check_note.expected_status", { status: 200 })}`],
    ["answered", { status: 403, missing: "게시판" }, false, `${status}, ${t("staff.wargame.check_note.missing", { text: "게시판" })}`],
    ["alerted", { expect: "traversal", alerts: [] }, false, t("staff.wargame.check_note.no_alert")],
    ["alerted", { expect: "SQL", alerts: [alert] }, false, t("staff.wargame.check_note.expect_missing", { expect: "SQL" })],
    ["alerted", { expect: "traversal", alerts: [alert] }, false, t("staff.wargame.check_note.benign_too")],
    ["values", { count: 3, accounts: ["admin", "bob"] }, false, t("staff.wargame.check_note.values_accounts", { count: 3, accounts: "admin, bob" })],
    ["values", { count: 3 }, true, t("staff.wargame.check_note.values", { count: 3 })],
    ["lost_before", { objectives: ["admin"] }, false, t("staff.wargame.check_note.lost_before", { objectives: "Admin account" })],
    ["owner_mode", { owner: "app", mode: "755" }, false, t("staff.wargame.check_note.owner_mode", { owner: "app", mode: "755" })],
    ["seconds", { seconds: "+0.0" }, true, ""],
    ["seconds", { seconds: "-3.4" }, false, t("staff.wargame.check_note.seconds", { seconds: "-3.4" })],
    ["ssh_exit", { exit_code: 255 }, false, t("staff.wargame.check_note.ssh_exit", { code: "255" })],
    ["not_taken", {}, false, t("staff.wargame.check_note.not_taken")],
    ["not_aimed", {}, false, t("staff.wargame.check_note.not_aimed")],
    ["check_not_printed", {}, false, t("staff.wargame.check_note.check_not_printed")],
    ["taken", { requests: ["board-sqli-search"] }, true, ""],
  ])("noted %s with %j says in Korean what was found", (note, params, passed, text) => {
    expect(checkFinding({ code: "", subject: "", detail: "english words", note, params, passed } as unknown as CheckLine, document).text).toBe(text);
  });

  it.each([
    ["benign_answered", "benign-25", {}, "GET /about/"],
    ["attack_alerted", "board-sqli-search", {}, "검색창 SQL 인젝션"],
    ["objective_lost", "admin", {}, "Admin account"],
    ["judge_file", "reset", { expected_owner: "root", expected_mode: "700" }, t("staff.wargame.check_line.judge_file", { file: "reset", owner: "root", mode: "700" })],
  ])("of %s about %s is named as staff know it", (code, subject, params, name) => {
    expect(checkLineName({ code, subject, passed: true, detail: "", note: "", params } as unknown as CheckLine, document)).toBe(name);
  });
});
