import type { components } from "../../src/api/schema";
import { refuse, reply } from "../fixture";

type Stored = components["schemas"]["StoredDocument"];
type DocumentBody = components["schemas"]["DocumentRequest"];

const UPDATED = "2026-11-19T05:30:00Z";
const FILES = { "/etc/nginx/modsecurity/crs/crs-setup.conf": "SecDefaultAction \"phase:1,log,auditlog,pass\"\n" };
const RULES = [
  "alert http $EXTERNAL_NET any -> $HOME_NET any (msg:\"SQLi attempt - URI\"; flow:established,to_server; http.uri; pcre:\"/union[\\s+]+select/i\"; classtype:web-application-attack; sid:9000001; rev:2;)",
  "",
  "alert http $EXTERNAL_NET any -> $HOME_NET any (msg:\"XSS attempt\"; flow:established,to_server; http.uri; pcre:\"/<script/i\"; classtype:web-application-attack; sid:9000003; rev:2;)",
].join("\n");

function wargameRound(id: number, wargame: string, title: string): Stored {
  return {
    problem: { id, wargame, side: "both", title, summary: "Placeholder summary for the match.", body: "", published: true, revision: 3, author: "staff-one", updated: UPDATED },
    round: { time_limit_s: 1800, bot_steps: ["1"] },
    start_posture: id === 7 ? { suricata_rules: RULES, waf_files: FILES } : null,
  };
}

const documents = new Map<number, Stored>([
  [7, wargameRound(7, "w1", "First wargame")],
  [8, wargameRound(8, "w2", "Second wargame")],
]);
let nextProblem = 9;

function listed() {
  return [...documents.values()].map((doc) => ({
    id: doc.problem.id, wargame: doc.problem.wargame, side: doc.problem.side,
    title: doc.problem.title, published: doc.problem.published, revision: doc.problem.revision, updated: doc.problem.updated,
  }));
}

const LEFT_BY_TESTS = 32;
const NOT_CHECKED = [{ path: "problem.wargame", code: "wargame_not_checked" as const, params: { choices: ["w1"] } }];

function manyListed() {
  const kept = [
    { wargame: "w1", title: "게시판 정렬 SQL 인젝션 방어", published: true }, { wargame: "w1", title: "게시판 계정 탈취 공격", published: false },
    { wargame: "w1", title: "게시판 1:1", published: true }, { wargame: "w2", title: "회원가입 플러그인 권한 상승 방어", published: true },
    { wargame: "w2", title: "기업 사이트 1:1", published: true }, { wargame: "w2", title: "기업 사이트 변조 공격", published: false },
  ];
  const left = Array.from({ length: LEFT_BY_TESTS }, (_, index) => ({ wargame: index % 2 ? "w1" : "w2", title: `Acceptance match ${index + 1}`, published: false }));
  return [...left, ...kept].map((one, index) => ({ ...one, id: index + 1, side: "defence" as const, revision: 1, updated: UPDATED }));
}

function found(id: string | undefined): Stored {
  return documents.get(Number(id)) ?? (documents.get(7) as Stored);
}

function stored(id: number, body: DocumentBody, revision: number): Stored {
  const doc: Stored = {
    problem: { ...body.problem, summary: body.problem.summary ?? "", body: body.problem.body ?? "", published: body.problem.published ?? false, id, revision, author: "staff-one", updated: new Date().toISOString() },
    round: body.round ?? null,
    start_posture: body.start_posture ? { ...body.start_posture, suricata_rules: body.start_posture.suricata_rules ?? "" } : null,
  };
  documents.set(id, doc);
  return doc;
}

export const fixtures = [
  reply("get", "/api/staff/problems/", () => listed()),
  reply("get", "/api/staff/problems/", () => manyListed(), { variant: "problems-left-by-tests" }),
  reply("get", "/api/staff/problems/{problem_id}/", (asked) => found(asked.params.problem_id)),
  reply("get", "/api/staff/problems/{problem_id}/", (asked) => {
    const line = manyListed().find((one) => one.id === Number(asked.params.problem_id));
    return line ? wargameRound(line.id, line.wargame, line.title) : found(asked.params.problem_id);
  }, { variant: "problems-left-by-tests" }),
  reply("post", "/api/staff/problems/", (asked) => stored(nextProblem++, asked.body as DocumentBody, 1), { status: 201 }),
  reply("put", "/api/staff/problems/{problem_id}/", (asked) => {
    const was = found(asked.params.problem_id);
    const { base_revision: _base, ...body } = asked.body ?? { ...was, base_revision: 0 };
    return stored(was.problem.id, body as DocumentBody, was.problem.revision + 1);
  }),
  refuse("put", "/api/staff/problems/{problem_id}/", 409, [{ path: "", code: "stale_revision", params: { current_revision: 8 } }], { variant: "stale" }),
  refuse("put", "/api/staff/problems/{problem_id}/", 400, NOT_CHECKED, { variant: "wargame-unchecked" }),
  refuse("post", "/api/staff/problems/", 400, NOT_CHECKED, { variant: "wargame-unchecked" }),
  refuse("put", "/api/staff/problems/{problem_id}/", 400, [
    { path: "start_posture.suricata_rules", code: "invalid", line: 4 },
    { path: "start_posture.waf_files./etc/nginx/defence/http.conf", code: "crs_refused", line: 2, params: { message: "access_log is the platform's measurement and stays as it is" } },
  ], { variant: "settings-refused" }),
  reply("delete", "/api/staff/problems/{problem_id}/", undefined),
  refuse("delete", "/api/staff/problems/{problem_id}/", 409, [{ path: "", code: "in_use" }], { variant: "in-use" }),
  reply("get", "/api/staff/problems/{problem_id}/export/", (asked) => {
    const { problem, round, start_posture } = found(asked.params.problem_id);
    const { id: _id, revision: _revision, author: _author, updated: _updated, ...fields } = problem;
    return { problem: fields, round, start_posture };
  }),
  reply("post", "/api/staff/problems/import/", (asked) => stored(nextProblem++, asked.body as DocumentBody, 1), { status: 201 }),
];
