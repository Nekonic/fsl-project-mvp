import { minutesFromNow, reply } from "../fixture";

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
  reply("get", "/api/rounds/{round_id}/defence/ids/rules/versions/", [
    { version: 2, applied_at: minutesFromNow(-6), tested: null, same_as_tested: false, sha: "5d1f0a9c3b7e44c2", source: "terminal" },
    { version: 1, applied_at: minutesFromNow(-14), tested: null, same_as_tested: false, sha: "a03c9e1d22f84b10", source: "setup" },
  ]),
  reply("get", "/api/rounds/{round_id}/defence/ids/rules/versions/", [], { variant: "untested" }),
  reply("get", "/api/rounds/{round_id}/defence/ids/rules/versions/{version}/", (asked) => ({
    version: Number(asked.params.version), applied_at: minutesFromNow(-6), tested: null, same_as_tested: false,
    sha: "5d1f0a9c3b7e44c2", source: "terminal" as const, files: [{ path: "local.rules", text: idsText }],
  })),
  reply("get", "/api/rounds/{round_id}/defence/waf/versions/", [
    { version: 2, applied_at: minutesFromNow(-9), tested: null, same_as_tested: false, sha: "9be1c04f7a3d2e58", source: "terminal" },
    { version: 1, applied_at: minutesFromNow(-14), tested: null, same_as_tested: false, sha: "17ac5e0b9d3f6a21", source: "setup" },
  ]),
  reply("get", "/api/rounds/{round_id}/defence/waf/versions/{version}/", (asked) => ({
    version: Number(asked.params.version), applied_at: minutesFromNow(-9), tested: null, same_as_tested: false,
    sha: "9be1c04f7a3d2e58", source: "terminal" as const, files: Object.entries(wafFiles).map(([path, text]) => ({ path, text })),
  })),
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
];
