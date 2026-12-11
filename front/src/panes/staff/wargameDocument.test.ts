import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { t } from "../../strings";
import {
  blankEntry, blankWargame, builtWargame, checkDetail, checkSubject, commandOf, commandText, judgeFilesOf, nextWargameId, requestOf, requestText, siteDomain,
  SITE_PORTS, triedEntry, wargameDraftOf, wargameFieldName, type CheckLine, type HttpRequest, type RequestEntry, type WargameDocument,
} from "./wargameDocument";

const EXAMPLES = ["w1", "w2"].map((wargame) => JSON.parse(readFileSync(`../wargames/${wargame}/wargame.json`, "utf-8")) as { wargame: { name: string; lead: string; about: string }; document: WargameDocument });
const ENTRIES: RequestEntry[] = EXAMPLES.flatMap((example) => [...example.document.benign_requests, ...example.document.attack_requests]);

function withoutPrefetch(request: HttpRequest): HttpRequest {
  const { prefetch: _prefetch, ...rest } = request;
  return { ...rest, method: rest.method ?? "GET" };
}

describe("wargame document", () => {
  it("writes every example request as a raw request and reads it back unchanged", () => {
    const requests = ENTRIES.filter((entry) => entry.request).map((entry) => entry.request as HttpRequest);
    expect(requests.length).toBeGreaterThan(20);
    for (const request of requests) expect(requestOf(requestText(request), request.prefetch)).toEqual({ ...withoutPrefetch(request), ...(request.prefetch ? { prefetch: request.prefetch } : {}) });
  });

  it("reads a typed request line, headers and a form body into the request a try sends", () => {
    expect(requestOf("post /accounts/login/?next=/\nOrigin: https://{site}\n\nusername=' OR 1=1--&password=x")).toEqual({
      method: "POST", path: "/accounts/login/", params: { next: "/" }, headers: { Origin: "https://{site}" }, data: { username: "' OR 1=1--", password: "x" },
    });
    expect(requestOf("GET /search/?q=it's 가방")).toEqual({ method: "GET", path: "/search/", params: { q: "it's 가방" } });
    expect(requestOf("POST /api/\n\n{\"a\": 1}").json).toEqual({ a: 1 });
  });

  it("reads a request line copied with its HTTP version, as a proxy's repeater or the browser's devtools copy it", () => {
    expect(requestOf("GET /search/?q=it's HTTP/1.1\nHost: w1.range.example.org")).toEqual({
      method: "GET", path: "/search/", params: { q: "it's" }, headers: { Host: "w1.range.example.org" },
    });
    expect(requestOf("GET /login/ HTTP/1.1")).toEqual({ method: "GET", path: "/login/" });
    expect(requestOf("POST /api/ HTTP/2\r\n\r\n{\"a\": 1}")).toEqual({ method: "POST", path: "/api/", json: { a: 1 } });
  });

  it("keeps an ampersand, a percent sign and a line break inside a value", () => {
    const request: HttpRequest = { method: "POST", path: "/", data: { body: "a && b\n100% sure", "x=y": "1" } };
    expect(requestOf(requestText(request))).toEqual(request);
  });

  it("writes every example tool run as one command line and reads it back unchanged", () => {
    const tools = ENTRIES.filter((entry) => entry.tool);
    expect(tools.length).toBeGreaterThan(3);
    for (const entry of tools) expect(commandOf(commandText(entry.tool, entry.args))).toEqual({ tool: entry.tool, args: entry.args ?? [] });
    expect(commandOf(`sqlmap --url "https://{site}/?sort=title" -p sort --dump`)).toEqual({ tool: "sqlmap", args: ["--url", "https://{site}/?sort=title", "-p", "sort", "--dump"] });
    expect(commandOf(commandText("curl", ["-H", "X: it's"]))).toEqual({ tool: "curl", args: ["-H", "X: it's"] });
  });

  it("names the judge files the objectives use, reset before check", () => {
    expect(judgeFilesOf([{ key: "a", name: "A", judge: "check", check: "x" }, { key: "b", name: "B", judge: "values_all" }])).toEqual(["reset", "check"]);
    expect(judgeFilesOf([])).toEqual([]);
    for (const example of EXAMPLES) expect(judgeFilesOf(example.document.objectives)).toEqual(example.document.judge_files);
  });

  it("saves an unchanged example as the document it was read from", () => {
    for (const example of EXAMPLES) {
      const stored = { id: "w1", ...example.wargame, site: "w1.range.example", revision: 1, version: null, passed_version: null, document: example.document };
      expect(builtWargame(wargameDraftOf(stored))).toEqual(example);
    }
  });

  it("starts a new wargame on port 80 with no starting IDS rules and nothing else filled in", () => {
    const blank = blankWargame();
    expect(blank.document.port).toBe(80);
    expect(blank.document.ids_rules).toBe("");
    expect([blank.wargame.name, blank.document.image, blank.document.objectives.length, blank.document.benign_requests.length]).toEqual(["", "", 0, 0]);
  });

  it("sends a try without the entry's name, its aimed objectives or an empty expect, so a draft row can be tried before it is saved", () => {
    const entry: RequestEntry = { name: "attack-1", title: "x", request: { method: "GET", path: "/" }, expect: "", objectives: ["a"] };
    expect(triedEntry(entry)).toEqual({ title: "x", request: { method: "GET", path: "/" } });
    expect(triedEntry({ ...entry, expect: "SQL" })).toEqual({ title: "x", request: { method: "GET", path: "/" }, expect: "SQL" });
  });

  it("gives a new row a name no other request of the document has", () => {
    const document = { ...blankWargame().document, attack_requests: [{ name: "attack-1" }], benign_requests: [{ name: "attack-2" }] } as WargameDocument;
    expect(blankEntry(document, "attack").name).toBe("attack-3");
    expect(blankEntry(document, "benign").name).toBe("benign-3");
  });

  it("shows the number a new wargame will take and the site it will answer on", () => {
    expect(nextWargameId([{ id: "w1" }, { id: "w3" }])).toBe("w2");
    expect(nextWargameId([])).toBe("w1");
    expect(siteDomain([{ id: "w1", site: "w1.range.example.org" }])).toBe("range.example.org");
  });

  it("offers the ports the platform allows, in the same order", () => {
    const config = readFileSync("../platform/cr/config.py", "utf-8");
    const declared = /^SITE_PORTS = \(([^)]*)\)/m.exec(config)?.[1] ?? "";
    expect(declared.split(",").map((one) => Number(one.trim())).filter(Boolean)).toEqual([...SITE_PORTS]);
  });

  it("names a refused field in Korean", () => {
    expect(wargameFieldName("wargame.name")).toBe(t("staff.wargame.name"));
    expect(wargameFieldName("document.attack_requests[2].expect")).toBe(t("staff.field.nth", { field: t("staff.wargame.attack"), n: 3 }));
    expect(wargameFieldName("document.judge_files")).toBe(t("staff.wargame.objectives"));
  });

  it("words every check note in Korean from its values and names a request by its title or its request line, never its key", () => {
    const board = EXAMPLES[0]!.document;
    const document = { ...board, benign_requests: [...board.benign_requests, { name: "benign-25", request: { method: "GET", path: "/about/" } }] };
    const line = (code: string, note: string, params: Record<string, unknown>, subject = ""): CheckLine => ({ code, subject, passed: false, detail: "english", note, params } as CheckLine);
    const sqlmap = board.attack_requests.find((entry) => entry.name === "board-sqli-orderby-sqlmap")!;
    expect(checkDetail(line("objective_lost", "taken", { requests: ["board-sqli-orderby-sqlmap", "benign-25"] }), document)).toBe(
      t("staff.wargame.check_note.taken", { requests: `${sqlmap.title}, GET /about/` }));
    expect(checkDetail(line("reset_values", "values", { count: 3, accounts: ["admin"] }), document)).toBe(t("staff.wargame.check_note.values_accounts", { count: 3, accounts: "admin" }));
    expect(checkDetail(line("attack_alerted", "alerted", { expect: "SQL", alerts: [] }), document)).toBe(
      `${t("staff.wargame.check_note.expect", { expect: "SQL" })}, ${t("staff.wargame.check_note.no_alert")}`);
    expect(checkDetail(line("benign_answered", "answered", { status: 403, expected_status: 200, missing: "게시판", alerts: [{ alert: "waf 949110 Inbound", count: 2 }] }), document)).toBe(
      [t("staff.wargame.check_note.status", { status: 403 }), t("staff.wargame.check_note.expected_status", { status: 200 }),
        t("staff.wargame.check_note.missing", { text: "게시판" }), t("staff.wargame.check_note.alerts", { alerts: `waf 949110 Inbound ${t("staff.wargame.try.count", { count: 2 })}` })].join(", "));
    expect(checkDetail(line("objective_lost", "not_aimed", {}), document)).toBe(t("staff.wargame.check_note.not_aimed"));
    expect(checkDetail(line("judge_file", "raw", {}), document)).toBe("english");
    expect(checkDetail(line("range_ready", "", {}), document)).toBe("");
    expect(checkSubject(line("benign_answered", "answered", { status: 200, alerts: [] }, "benign-25"), document)).toBe("GET /about/");
    for (const note of ["seconds", "values", "lost_before", "answered", "alerted", "taken", "not_taken", "not_aimed", "check_printed", "check_not_printed"]) {
      expect(checkDetail(line("objective_lost", note, { seconds: "+0.1", count: 1, accounts: [], objectives: [], status: 200, alerts: [], expect: "x", requests: [] }), document)).not.toMatch(/[a-z]{4,} [a-z]{3,}/);
    }
  });
});
