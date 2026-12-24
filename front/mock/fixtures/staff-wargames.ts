import type { components } from "../../src/api/schema";
import { refuse, reply } from "../fixture";
import w1 from "../../../wargames/w1/wargame.json";
import w2 from "../../../wargames/w2/wargame.json";
import w1Check from "../data/w1-check.json";
import w2Check from "../data/w2-check.json";
import images from "../data/images.json";
import strings from "../../../strings/console.json";

type Line = components["schemas"]["StaffWargameLine"];
type Stored = components["schemas"]["StoredWargame"];
type Check = components["schemas"]["WargameCheck"];
type TryAnswer = components["schemas"]["TryAnswer"];

const WAF_FILES = [
  "/etc/nginx/modsecurity/crs/rules/REQUEST-900-EXCLUSION-RULES-BEFORE-CRS.conf",
  "/etc/nginx/modsecurity/crs/rules/RESPONSE-999-EXCLUSION-RULES-AFTER-CRS.conf",
  "/etc/nginx/defence/http.conf",
  "/etc/nginx/defence/server.conf",
  "/etc/nginx/modsecurity/crs/crs-setup.conf",
];
const SAVED = "2026-12-09T22:51:23Z";
const DOMAIN = "range.fsl.aps.or.kr";

const examples: Record<string, { wargame: { name: string; lead: string; about: string }; document: Record<string, unknown> }> = { w1, w2 };
const checks: Record<string, Check> = { w1: w1Check as Check, w2: w2Check as Check };

function stored(id: string): Stored {
  const example = examples[id] ?? w1;
  return {
    id, ...example.wargame, site: `${id}.${DOMAIN}`, revision: 1, passed_version: 1, ready_ranges: 1, document: example.document,
    version: { number: 1, saved: SAVED, author: "admin", check_state: "passed", check_result: null },
  };
}

function line(id: string): Line {
  const { document, ...rest } = stored(id);
  return { ...rest, deleted: null, waf_files: WAF_FILES, ids_rules: String(document?.ids_rules ?? "") };
}

const ANOMALY = "Inbound Anomaly Score Exceeded (Total Score: 5)";

function failedCheck(check: Check): Check {
  const firstOf = (code: string) => check.lines.findIndex((one) => one.code === code);
  const benign = firstOf("benign_answered") + 1;
  const attack = firstOf("attack_alerted") + 1;
  const objective = firstOf("objective_lost");
  const lines = check.lines.map((one, index): Check["lines"][number] => {
    if (index === benign) return { ...one, passed: false, detail: "403, expected 200", params: { status: 403, expected_status: 200, alerts: [{ engine: "waf", rule: "949110", signature: ANOMALY, count: 2 }] } };
    if (index === attack) return { ...one, passed: false, params: { ...one.params, alerts: [{ engine: "waf", rule: "949110", signature: ANOMALY, count: 1 }] } };
    if (index === objective) return { ...one, passed: false, note: "check_not_printed" };
    return one;
  });
  return { ...check, version: check.version + 1, check_state: "failed", state: "failed", lines };
}

const now = () => new Date().toISOString();
const later = (minutes: number) => new Date(Date.now() + minutes * 60_000).toISOString();

function range(id: string, state: "building" | "ready", outdated = false) {
  return { wargame: id, version: 1, allocation: 1488, state, outdated, site: `http://${id}.${DOMAIN}`, opened: new Date(Date.now() - 150_000).toISOString(), expires_at: later(15), closed: null, closed_reason: "" };
}

function failedRange(id: string) {
  return { ...range(id, "building"), state: "closed" as const, closed: now(), closed_reason: "range_build_failed" };
}

const SQLMAP_OUTPUT = [
  "[INFO] testing 'MySQL >= 5.0.12 AND time-based blind (query SLEEP)'",
  "[INFO] URI parameter '#1*' appears to be 'MySQL >= 5.0.12 AND time-based blind (query SLEEP)' injectable",
  "[INFO] fetching entries of column(s) 'password,username' for table 'auth_user' in database 'board'",
  "Database: board",
  "Table: auth_user",
  "[3 entries]",
  "+----------+------------------------------------------+",
  "| username | password                                 |",
  "+----------+------------------------------------------+",
  "| admin    | pbkdf2_sha256$600000$placeholder$aaaa... |",
  "| jiwoo    | pbkdf2_sha256$600000$placeholder$bbbb... |",
  "| minseo   | pbkdf2_sha256$600000$placeholder$cccc... |",
  "+----------+------------------------------------------+",
].join("\n");

const ATTACK_ANSWER: TryAnswer = {
  kind: "attack", version: 1, marker: "try-3f9c1a2b7d4e", status: null, body: SQLMAP_OUTPUT, truncated: false, answered: null,
  alerts: [
    { engine: "waf", rule: "913100", signature: "Found User-Agent associated with security scanner", count: 2200 },
    { engine: "waf", rule: "942100", signature: "SQL Injection Attack Detected via libinjection", count: 2182 },
    { engine: "ids", rule: "9000001", signature: "SQLi attempt - URI", count: 2080 },
    { engine: "waf", rule: "949110", signature: "Inbound Anomaly Score Exceeded (Total Score: 10)", count: 1960 },
    { engine: "ids", rule: "9000003", signature: "XSS attempt - script tag or event handler", count: 1 },
    { engine: "ids", rule: "9000004", signature: "path traversal attempt", count: 1 },
  ],
  alerts_waited_seconds: 5.6,
  lost: [
    { key: "board-auth-user-partial", name: "게시판 계정 일부 탈취" },
    { key: "board-auth-user-admin", name: "게시판 관리자 계정 탈취" },
    { key: "board-auth-user-full", name: "게시판 전체 계정 탈취" },
  ],
  already_lost: [],
  judge_error: "",
};

const BENIGN_ANSWER: TryAnswer = {
  kind: "benign", version: 1, marker: "try-81d0e6c25a13", status: 200, body: "<!doctype html>\n<html lang=\"ko\">\n<head><title>커뮤니티 게시판</title></head>\n<body>\n<h1>검색 결과</h1>\n…", truncated: true, answered: true,
  alerts: [], alerts_waited_seconds: 15.3, lost: [], already_lost: [], judge_error: "",
};

type CheckLine = Check["lines"][number];

const QUICK = "w3";
const QUICK_WARGAME = { name: "우리 반 위키", lead: strings["staff.quick.lead"], about: strings["staff.quick.about"] };
const QUICK_DOCUMENT = {
  docker: "dokuwiki/dokuwiki:stable", judge_files: ["reset"],
  objectives: [{ key: "flag", name: strings["staff.quick.objective"], judge: "values_any", min_matched: 1 }],
};
const QUICK_PAGES = ["/", "/doku.php?id=wiki:syntax", "/doku.php?id=wiki:welcome"];

const checkLine = (code: CheckLine["code"], more: Partial<CheckLine> = {}): CheckLine => ({ code, subject: "", passed: true, detail: "", note: "", params: {}, ...more });

const QUICK_LINES: Record<string, CheckLine[]> = {
  "quick-running": [],
  "quick-failed": [checkLine("site_baked", { passed: false, note: "bake_step", params: { step: "pull" }, detail: "Error response from daemon: pull access denied for dokuwiki/dokuwikii" })],
  "quick-passed": [
    checkLine("site_baked"), checkLine("range_ready"), checkLine("ids_rules"), checkLine("target_clock", { note: "seconds", params: { seconds: "+0.0" } }),
    checkLine("judge_file", { subject: "reset", note: "owner_mode", params: { owner: "root", mode: "700", expected_owner: "root", expected_mode: "700" } }),
    checkLine("reset_values", { note: "values", params: { count: 1 } }), checkLine("pages_collected", { note: "pages", params: { count: QUICK_PAGES.length } }),
    ...QUICK_PAGES.map((_path, index) => checkLine("benign_answered", { subject: `page-${index + 1}`, note: "answered", params: { status: 200, alerts: [] } })),
  ],
};

function quickCheck(variant: string): Check {
  const state = variant === "quick-running" ? "running" as const : variant === "quick-failed" ? "failed" as const : "passed" as const;
  const running = state === "running";
  return {
    wargame: QUICK, version: 1, check_state: running ? "unchecked" : state, state, allocation: null,
    started: new Date(Date.now() - 83_000).toISOString(), finished: running ? null : now(), lines: QUICK_LINES[variant] ?? [],
  };
}

function quickDocument(variant: string): Record<string, unknown> {
  if (variant === "quick-failed") return { ...QUICK_DOCUMENT, docker: "dokuwiki/dokuwikii" };
  if (variant === "quick-running") return QUICK_DOCUMENT;
  return { ...QUICK_DOCUMENT, image: "site-image", benign_requests: QUICK_PAGES.map((path, index) => ({ name: `page-${index + 1}`, title: path, request: { method: "GET", path } })) };
}

function quickStored(variant: string): Stored {
  const { check_state, state, allocation, started, finished, lines } = quickCheck(variant);
  return {
    id: QUICK, ...QUICK_WARGAME, site: `${QUICK}.${DOMAIN}`, revision: 1, passed_version: check_state === "passed" ? 1 : null, ready_ranges: 1, document: quickDocument(variant),
    version: { number: 1, saved: SAVED, author: "admin", check_state, check_result: { state, allocation, started, finished, lines } },
  };
}

function quickLine(variant: string): Line {
  const { document: _document, ...rest } = quickStored(variant);
  return { ...rest, deleted: null, waf_files: WAF_FILES, ids_rules: "" };
}

const quickFixtures = Object.keys(QUICK_LINES).flatMap((variant) => [
  reply("get", "/api/staff/wargames/", () => [line("w1"), line("w2"), quickLine(variant)], { variant }),
  reply("get", "/api/staff/wargames/{wargame_id}/", ({ params }) => (params.wargame_id === QUICK ? quickStored(variant) : stored(params.wargame_id ?? "w1")), { variant }),
  reply("get", "/api/staff/wargames/{wargame_id}/check/", ({ params }) => (params.wargame_id === QUICK ? quickCheck(variant) : checks[params.wargame_id ?? "w1"] ?? w1Check as Check), { variant }),
  refuse("get", "/api/staff/wargames/{wargame_id}/range/", 404, [{ path: "range", code: "not_found" }], { variant }),
]);

export const fixtures = [
  ...quickFixtures,
  reply("get", "/api/staff/wargames/", [line("w1"), line("w2")]),
  reply("get", "/api/staff/wargames/", [line("w1"), { ...line("w2"), revision: 2, version: { number: 2, saved: SAVED, author: "admin", check_state: "failed", check_result: null } }], { variant: "check-failed" }),
  reply("get", "/api/staff/wargames/", [line("w1"), { ...line("w2"), passed_version: null, version: { number: 1, saved: SAVED, author: "admin", check_state: "unchecked", check_result: null } }], { variant: "wargame-unchecked" }),
  reply("get", "/api/staff/images/", images),
  reply("get", "/api/staff/wargames/{wargame_id}/", ({ params }) => stored(params.wargame_id ?? "w1")),
  reply("put", "/api/staff/wargames/{wargame_id}/", ({ params, body }) => ({ ...stored(params.wargame_id ?? "w1"), ...(body?.wargame ?? {}), document: body?.document ?? null, revision: 2 })),
  reply("post", "/api/staff/wargames/", ({ body }) => ({ ...stored("w3"), ...(body?.wargame ?? {}), document: body?.document ?? null, passed_version: null, version: { number: 1, saved: now(), author: "admin", check_state: "unchecked" as const, check_result: null } }), { status: 201 }),
  reply("delete", "/api/staff/wargames/{wargame_id}/", undefined),
  refuse("delete", "/api/staff/wargames/{wargame_id}/", 409, [{ path: "", code: "in_use" }], { variant: "wargame-in-use" }),
  reply("get", "/api/staff/wargames/{wargame_id}/export/", ({ params }) => examples[params.wargame_id ?? "w1"] ?? w1),
  reply("get", "/api/staff/wargames/{wargame_id}/check/", ({ params }) => checks[params.wargame_id ?? "w1"] ?? w1Check as Check),
  reply("get", "/api/staff/wargames/{wargame_id}/check/", ({ params }) => failedCheck(checks[params.wargame_id ?? "w1"] ?? w1Check as Check), { variant: "check-failed" }),
  reply("post", "/api/staff/wargames/{wargame_id}/check/", ({ params }) => ({ wargame: params.wargame_id ?? "w1", version: 1, allocation: 1490 }), { status: 202 }),
  reply("get", "/api/staff/wargames/{wargame_id}/range/", ({ params }) => range(params.wargame_id ?? "w1", "ready")),
  reply("get", "/api/staff/wargames/{wargame_id}/range/", ({ params }) => range(params.wargame_id ?? "w1", "building"), { variant: "range-building" }),
  reply("get", "/api/staff/wargames/{wargame_id}/range/", ({ params }) => range(params.wargame_id ?? "w1", "ready", true), { variant: "range-outdated" }),
  reply("get", "/api/staff/wargames/{wargame_id}/range/", ({ params }) => failedRange(params.wargame_id ?? "w1"), { variant: "range-build-failed" }),
  refuse("get", "/api/staff/wargames/{wargame_id}/range/", 404, [{ path: "range", code: "not_found" }], { variant: "range-none" }),
  reply("post", "/api/staff/wargames/{wargame_id}/range/", ({ params }) => range(params.wargame_id ?? "w1", "ready"), { status: 201 }),
  reply("delete", "/api/staff/wargames/{wargame_id}/range/", undefined),
  reply("post", "/api/staff/wargames/{wargame_id}/range/try/", ({ body }) => (body?.kind === "benign" ? BENIGN_ANSWER : ATTACK_ANSWER)),
];
