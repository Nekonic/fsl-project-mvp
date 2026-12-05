import type { components } from "../../src/api/schema";
import { minutesFromNow, refuse, reply } from "../fixture";

type RuleTestResult = components["schemas"]["RuleTestResult"];
type RuleError = components["schemas"]["RuleError"];

const idsText = [
  "# Suricata rules for this network. sids 9000000-9999999.",
  "",
  "alert http $EXTERNAL_NET any -> $HOME_NET any (msg:\"SQLi attempt - URI\"; flow:established,to_server; http.uri; pcre:\"/(\\x27[\\s+]*(or|and)[\\s+]*[\\x27\\d]|union[\\s+]+select)/i\"; classtype:web-application-attack; sid:9000001; rev:3;)",
  "",
  "alert http $EXTERNAL_NET any -> $HOME_NET any (msg:\"XSS attempt - script tag or event handler\"; flow:established,to_server; http.uri; pcre:\"/(<script|%3cscript|javascript:)/i\"; classtype:web-application-attack; sid:9000003; rev:2;)",
  "",
  "alert http $EXTERNAL_NET any -> $HOME_NET any (msg:\"path traversal attempt\"; flow:established,to_server; http.uri.raw; pcre:\"/(\\.\\.(%2f|%5c|[\\/\\\\])|%2e%2e)/i\"; classtype:web-application-attack; sid:9000004; rev:3;)",
  "",
  "alert http $EXTERNAL_NET any -> $HOME_NET any (msg:\"SQLi attempt - sort parameter\"; flow:established,to_server; http.uri; content:\"sort=\"; nocase; pcre:\"/sort=[^&]*(\\(select|case[\\s+]+when|sleep\\()/i\"; classtype:web-application-attack; sid:9000005; rev:1;)",
].join("\n");

const wafFiles: Record<string, string> = {
  "/etc/nginx/modsecurity/crs/crs-setup.conf": "SecDefaultAction \"phase:1,log,auditlog,pass\"\nSecDefaultAction \"phase:2,log,auditlog,pass\"\n",
  "/etc/nginx/modsecurity/crs/rules/REQUEST-900-EXCLUSION-RULES-BEFORE-CRS.conf": "SecRule REQUEST_FILENAME \"@beginsWith /\" \"id:10001,phase:1,pass,nolog,ctl:ruleRemoveTargetByTag=attack-sqli;ARGS:sort\"\n",
  "/etc/nginx/modsecurity/crs/rules/RESPONSE-999-EXCLUSION-RULES-AFTER-CRS.conf": "",
  "/etc/nginx/defence/http.conf": "limit_req_zone $binary_remote_addr zone=perip:10m rate=5r/s;\n",
  "/etc/nginx/defence/board.com.conf": "",
  "/etc/nginx/defence/corp.com.conf": "",
};

const LOGGING = /(^|[\s;{}])(access_log|log_format|error_log|set_real_ip_from|real_ip_header)\b|SecAudit/;

function unbalancedLines(text: string): RuleError[] {
  return text.split("\n").flatMap((line, index) => {
    if (!line.startsWith("alert")) return [];
    const opened = (line.match(/\(/g) ?? []).length - (line.match(/\\\(/g) ?? []).length;
    const closed = (line.match(/\)/g) ?? []).length - (line.match(/\\\)/g) ?? []).length;
    return opened === closed ? [] : [{ path: "text", code: "suricata_syntax", line: index + 1, message: "invalid character in pcre" }];
  });
}

function refusedFiles(files: Record<string, string> | undefined): RuleError[] {
  return Object.entries(files ?? {}).flatMap(([path, text]) => text.split("\n").flatMap((line, index) =>
    LOGGING.test(line) ? [{ path, code: "crs_refused", line: index + 1, message: "the platform's measurement stays as it is" }] : []));
}

const benign = ["board-normal-search", "board-normal-search-with-apostrophe", "board-normal-post-list", "board-normal-sort", "board-normal-comment"];

function idsResult(test: number, errors: RuleError[]): RuleTestResult {
  if (errors.length) return { test, running: false, ok: false, passed: false, failed_benign: [], untested_benign: [], denied_customers: [], mistake: null, errors, cases: [], untested: [], against_applied: [] };
  return {
    test,
    running: false,
    ok: true,
    passed: true,
    failed_benign: [],
    untested_benign: [],
    denied_customers: [],
    mistake: null,
    errors: [],
    cases: [
      { case: "board-sqli-search", malicious: true, alerted: true, refused: null, corroborated: true, recorded_run: false, kind: "attack" as const, sent: true, denied: false, alerts: [{ rule: "9000001", signature: "SQLi attempt - URI" }] },
      { case: "board-xss-script-tag-in-search", malicious: true, alerted: true, refused: null, corroborated: true, recorded_run: false, kind: "probe" as const, sent: false, denied: false, alerts: [{ rule: "9000003", signature: "XSS attempt - script tag or event handler" }] },
      { case: "board-sqli-orderby-sqlmap-detect", malicious: true, alerted: true, refused: null, corroborated: true, recorded_run: true, kind: "tool" as const, sent: false, denied: false, alerts: [{ rule: "9000005", signature: "SQLi attempt - sort parameter" }] },
      { case: "board-path-traversal-static", malicious: true, alerted: true, refused: null, corroborated: false, recorded_run: false, kind: "probe" as const, sent: false, denied: false, alerts: [{ rule: "9000004", signature: "path traversal attempt" }] },
      ...benign.map((name) => ({ case: name, malicious: false, alerted: false, refused: null, corroborated: null, recorded_run: false, kind: "benign" as const, sent: false, denied: false, alerts: [] })),
    ],
    untested: [],
    against_applied: [{ case: "board-sqli-orderby-sqlmap-detect", was: false, now: true, was_denied: false, now_denied: false }],
    attacker_requests: { count: 0, replayed: 0, refused: 0, tool_runs: 1, origin_denied: 0, passed: 0, passed_requests: [], rest: 0 },
    attack_cases: { count: 1, refused: 0, alerted: 1, denied: 0, passed: 1 },
    probe_cases: { count: 2, refused: 0, alerted: 2, denied: 0, passed: 2 },
    summary: {
      attack_cases: { count: 1, refused: 0, alerted: 1, denied: 0, passed: 1 },
      tool_cases: { count: 1, refused: 0, alerted: 1, denied: 0, passed: 1 },
      probe_cases: { count: 2, refused: 0, alerted: 2, denied: 0, passed: 2 },
      benign_cases: { count: benign.length, refused: 0, alerted: 0, denied: 0, passed: benign.length },
      attacker_requests: { count: 162, refused: 0, denied: 0, passed: 0, untested: 162 },
      tool_runs: { count: 1, denied: 0, untested: 1 },
    },
    untested_tools: [{ tool: "sqlmap", runs: 1, denied: 0 }],
  };
}

function wafResult(test: number, errors: RuleError[]): RuleTestResult {
  if (errors.length) return { test, running: false, ok: false, passed: false, failed_benign: [], untested_benign: [], denied_customers: [], mistake: null, errors, cases: [], untested: [], against_applied: [] };
  return {
    test,
    running: false,
    ok: true,
    passed: true,
    failed_benign: [],
    untested_benign: [],
    denied_customers: [],
    mistake: null,
    errors: [],
    cases: [
      { case: "board-sqli-search", malicious: true, alerted: true, refused: true, corroborated: true, recorded_run: false, kind: "attack" as const, sent: true, denied: false, alerts: [{ rule: "942100", signature: "SQL Injection Attack Detected via libinjection" }] },
      { case: "board-xss-script-tag-in-search", malicious: true, alerted: true, refused: true, corroborated: true, recorded_run: false, kind: "probe" as const, sent: false, denied: false, alerts: [{ rule: "941100", signature: "XSS Attack Detected via libinjection" }] },
      { case: "board-path-traversal-static", malicious: true, alerted: true, refused: true, corroborated: true, recorded_run: false, kind: "probe" as const, sent: false, denied: false, alerts: [{ rule: "930100", signature: "Path Traversal Attack (/../)" }] },
      { case: "board-sqli-orderby", title: "sort 파라미터 SQL 인젝션", malicious: true, alerted: false, refused: false, corroborated: null, recorded_run: false, kind: "attack" as const, sent: true, denied: true, alerts: [] },
      { case: "board-normal-search-with-apostrophe", malicious: false, alerted: true, refused: false, corroborated: null, recorded_run: false, kind: "benign" as const, sent: false, denied: false, alerts: [{ rule: "942100", signature: "SQL Injection Attack Detected via libinjection" }] },
      ...benign.filter((name) => name !== "board-normal-search-with-apostrophe").map((name) => ({ case: name, malicious: false, alerted: false, refused: false, corroborated: null, recorded_run: false, kind: "benign" as const, sent: false, denied: false, alerts: [] })),
    ],
    untested: [{ case: "board-sqli-orderby-sqlmap", reason: "tool_case" }],
    against_applied: [],
    attacker_requests: { count: 49, replayed: 46, refused: 41, tool_runs: 2, origin_denied: 3, passed: 5, passed_requests: [{ method: "GET", host: "board.com", path: "/board/?page=2", count: 3 }, { method: "POST", host: "board.com", path: "/login/", count: 2 }], rest: 0 },
    attack_cases: { count: 2, refused: 1, alerted: 1, denied: 1, passed: 0 },
    probe_cases: { count: 2, refused: 2, alerted: 2, denied: 0, passed: 0 },
    summary: {
      attack_cases: { count: 2, refused: 1, alerted: 1, denied: 1, passed: 0 },
      tool_cases: { count: 0, refused: 0, alerted: 0, denied: 0, passed: 0 },
      probe_cases: { count: 2, refused: 2, alerted: 2, denied: 0, passed: 0 },
      benign_cases: { count: benign.length, refused: 0, alerted: 1, denied: 0, passed: benign.length },
      attacker_requests: { count: 49, refused: 41, denied: 3, passed: 5, untested: 0 },
    },
    untested_tools: [{ tool: "nikto", runs: 1, denied: 0 }, { tool: "sqlmap", runs: 1, denied: 0 }],
  };
}

let nextTest = 13;
const testFinishesAt = new Map<number, number>();
const idsHead = { version: 2 };
const wafHead = { version: 2 };

const alerts = [
  { engine: "ids", rule: "9000001", signature: "SQLi attempt - URI", uri: "/search/?q=' OR 1=1--", blocked: false, at: -18 },
  { engine: "waf", rule: "942100", signature: "SQL Injection Attack Detected via libinjection", uri: "/search/?q=' OR 1=1--", blocked: true, at: -18 },
  { engine: "ids", rule: "9000003", signature: "XSS attempt - script tag or event handler", uri: "/search/?q=<script>alert(1)</script>", blocked: false, at: -17 },
  { engine: "waf", rule: "941100", signature: "XSS Attack Detected via libinjection", uri: "/search/?q=<script>alert(1)</script>", blocked: true, at: -17 },
  { engine: "waf", rule: "913100", signature: "Found User-Agent associated with security scanner", uri: "/?sort=posts_post.id", blocked: true, at: -15 },
  { engine: "waf", rule: "949110", signature: "Inbound Anomaly Score Exceeded (Total Score: 5)", uri: "/?sort=posts_post.id", blocked: true, at: -11 },
].map((one, index) => ({
  id: index + 1,
  time: minutesFromNow(one.at),
  engine: one.engine,
  rule: one.rule,
  signature: one.signature,
  src_ip: "5.188.10.10",
  request_id: `marker-${index + 1}`,
  uri: one.uri,
  blocked: one.blocked,
}));

export const fixtures = [
  reply("get", "/api/rounds/{round_id}/defence/ids/rules/", () => ({ text: idsText, path: "/var/lib/suricata/rules/local.rules", version: idsHead.version, recorded: true, tested: null })),
  reply("get", "/api/rounds/{round_id}/defence/ids/rules/versions/", [
    { version: 2, applied_at: minutesFromNow(-6), tested: null, same_as_tested: false, sha: "5d1f0a9c3b7e44c2", source: "terminal" },
    { version: 1, applied_at: minutesFromNow(-14), tested: null, same_as_tested: false, sha: "a03c9e1d22f84b10", source: "setup" },
  ]),
  reply("get", "/api/rounds/{round_id}/defence/ids/rules/versions/", [], { variant: "untested" }),
  reply("post", "/api/rounds/{round_id}/defence/ids/rules/test/", (asked) => idsResult(nextTest++, unbalancedLines(asked.body?.text ?? ""))),
  refuse("post", "/api/rounds/{round_id}/defence/ids/rules/test/", 409, [{ path: "", code: "test_busy" }], { variant: "busy" }),
  reply("get", "/api/rounds/{round_id}/defence/ids/rules/tests/{test_id}/", (asked) => idsResult(Number(asked.params.test_id), [])),
  reply("get", "/api/rounds/{round_id}/defence/ids/rules/versions/{version}/", (asked) => ({
    version: Number(asked.params.version), applied_at: minutesFromNow(-6), tested: null, same_as_tested: false,
    sha: "5d1f0a9c3b7e44c2", source: "terminal" as const, files: [{ path: "local.rules", text: idsText }],
  })),
  reply("get", "/api/rounds/{round_id}/defence/waf/", () => ({
    files: Object.entries(wafFiles).map(([path, text]) => ({ path, text })), sha: "9be1c04f7a3d2e58", version: wafHead.version, recorded: true, tested: null, rule_engine: "DetectionOnly" as const, checked: true,
  })),
  reply("get", "/api/rounds/{round_id}/defence/waf/versions/", [
    { version: 2, applied_at: minutesFromNow(-9), tested: null, same_as_tested: false, sha: "9be1c04f7a3d2e58", source: "terminal" },
    { version: 1, applied_at: minutesFromNow(-14), tested: null, same_as_tested: false, sha: "17ac5e0b9d3f6a21", source: "setup" },
  ]),
  reply("get", "/api/rounds/{round_id}/defence/waf/versions/{version}/", (asked) => ({
    version: Number(asked.params.version), applied_at: minutesFromNow(-9), tested: null, same_as_tested: false,
    sha: "9be1c04f7a3d2e58", source: "terminal" as const, files: Object.entries(wafFiles).map(([path, text]) => ({ path, text })),
  })),
  reply("post", "/api/rounds/{round_id}/defence/waf/check/", (asked) => {
    const errors = refusedFiles(asked.body?.files);
    return { ok: errors.length === 0, errors };
  }),
  reply("post", "/api/rounds/{round_id}/defence/waf/test/", (asked) => wafResult(nextTest++, refusedFiles(asked.body?.files))),
  reply("get", "/api/rounds/{round_id}/defence/waf/tests/{test_id}/", (asked) => wafResult(Number(asked.params.test_id), [])),
  reply("post", "/api/rounds/{round_id}/defence/waf/test/", () => {
    const test = nextTest++;
    testFinishesAt.set(test, Date.now() + 10_000);
    return { ...wafResult(test, []), running: true };
  }, { variant: "test-running" }),
  reply("get", "/api/rounds/{round_id}/defence/waf/tests/{test_id}/", (asked) => {
    const test = Number(asked.params.test_id);
    return { ...wafResult(test, []), running: Date.now() < (testFinishesAt.get(test) ?? 0) };
  }, { variant: "test-running" }),
  reply("post", "/api/rounds/{round_id}/defence/waf/apply/", (asked) => {
    wafHead.version += 1;
    Object.assign(wafFiles, asked.body?.files ?? {});
    return { version: wafHead.version, applied_at: minutesFromNow(0), same_as_tested: asked.body?.tested !== null && asked.body?.tested !== undefined, sha: "c4e8a1f05b9d7362" };
  }),
  reply("get", "/api/rounds/{round_id}/defence/alerts/", (asked) => {
    const after = Number(asked.query.get("after") ?? 0);
    const before = asked.query.get("before");
    const engine = asked.query.get("engine");
    const rule = asked.query.get("rule");
    const src = asked.query.get("src");
    const matching = alerts.filter((one) => (!engine || one.engine === engine) && (!rule || one.rule === rule) && (!src || one.src_ip === src));
    if (before !== null) {
      const older = matching.filter((one) => Number(before) === 0 || one.id < Number(before)).sort((a, b) => b.id - a.id);
      return { alerts: older, next: older.length ? Math.min(...older.map((one) => one.id)) : Number(before), more: false, total: matching.length };
    }
    const shown = matching.filter((one) => one.id > after);
    return { alerts: shown, next: shown.length ? Math.max(...shown.map((one) => one.id)) : after, more: false, total: matching.length };
  }),
  reply("get", "/api/rounds/{round_id}/defence/traffic/", {
    by_origin: [
      { ip: "181.8.0.10", requests: 2012, refused: 0, last_at: minutesFromNow(-3), spent_by: "" },
      { ip: "5.188.10.10", requests: 1000, refused: 1000, last_at: minutesFromNow(-11), spent_by: "deny" },
      { ip: "175.192.0.11", requests: 31, refused: 0, last_at: minutesFromNow(-1), spent_by: "" },
    ],
    next: "",
    settle_seconds: 15,
  }),
  reply("get", "/api/rounds/{round_id}/defence/probes/", [
    { case: "board-sqli-search", malicious: true, recorded: true, tool_case: false },
    { case: "board-sqli-orderby-sqlmap", malicious: true, recorded: true, tool_case: true },
    { case: "board-normal-search", malicious: false, recorded: true, tool_case: false },
  ]),
];
