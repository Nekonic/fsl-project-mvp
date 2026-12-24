import { minutesFromNow, reply } from "../fixture";
import { COMMUNITY } from "../wargames";

const OBJECTIVES = [
  { key: "board-auth-user-partial", name: "게시판 계정 일부 탈취", lost: true },
  { key: "board-auth-user-admin", name: "게시판 관리자 계정 탈취", lost: false },
  { key: "board-auth-user-full", name: "게시판 전체 계정 탈취", lost: false },
];

const STEPS = [
  { key: "visit", name: "대상 사이트 접속", done: true },
  { key: "scan", name: "nmap으로 포트 스캔", done: true },
  { key: "search", name: "검색 페이지에 요청 보내기", done: true },
  { key: "sqlmap", name: "sqlmap 실행", done: false },
  { key: "loot", name: "탈취 데이터 제출", done: false },
];

const objectiveRows = OBJECTIVES.map((one) => ({ key: one.key, name: one.name, state: one.lost ? "lost" as const : "kept" as const, penalty: false }));
const objectiveLines = OBJECTIVES.map((one) => ({ key: one.key, name: one.name, group: "objective" as const, done: one.lost }));
const stepLines = STEPS.map((one) => ({ key: one.key, name: one.name, group: "step" as const, done: one.done }));

const players = (matchup: string) => [
  { side: "attack" as const, client: "human" as const, username: "learner-one", bot_name: "", step: "", bot_run: null, left_of_round_s: null },
  matchup === "sandbox"
    ? { side: "defence" as const, client: "human" as const, username: "learner-one", bot_name: "", step: "", bot_run: null, left_of_round_s: null }
    : { side: "defence" as const, client: "bot" as const, username: null, bot_name: "defender", step: "1", bot_run: "running" as const, left_of_round_s: null },
];

const round = (id: number, matchup: string) => ({
  round: id, allocation: 12, wargame: "w1", wargame_shown: COMMUNITY, problem: matchup === "sandbox" ? null : 7, matchup, phase: "running" as const, ending: false, starting_since: null,
  players: players(matchup), started: minutesFromNow(-8), ends_at: minutesFromNow(12.6), ended: null, end_reason: "", ended_by: "",
  ended_by_role: "" as const, operated: true, opened_by: "learner-one", judge_at: null,
});

const brief = (matchup: string) => matchup === "sandbox"
  ? { title: "", summary: "", body: "" }
  : { title: "게시판 회원 계정 탈취", summary: "w1.range.fsl.aps.or.kr 게시판의 회원 계정을 빼내 탈취 데이터로 제출하세요.", body: "게시판의 회원 계정을 빼내 탈취 데이터로 제출하세요." };

const attackState = (id: number, matchup: string) => ({
  round: id, matchup, phase: "running", started: minutesFromNow(-8), ends_at: minutesFromNow(12.6), end_reason: "", brief: brief(matchup),
  target: { public_url: "https://w1.range.fsl.aps.or.kr/", hosts: ["w1.range.fsl.aps.or.kr"] },
  objectives: objectiveRows,
  origins: [{ id: "ru-1", label: "RU", ip: "5.188.10.35", spent_at: null, spent_by: "" }],
  remaining: { origin: { id: "ru-1", label: "RU", ip: "5.188.10.35" }, left: 30, total: 30, spent: [], origin_spent: false },
  takes_loot: true,
  missions: matchup === "sandbox" ? [...stepLines, ...objectiveLines] : objectiveLines,
});

const defenceState = (id: number, matchup: string) => ({
  ...attackState(id, matchup), ids: { version: 1 }, waf: { version: 1 }, alerts_total: 12, mistakes: { counted: matchup === "sandbox", allowed: 3, left: 3, made: [] },
});

const me = { user: "learner-one", is_staff: false, must_change_password: false, approved: true, pending_accounts: null };

export const fixtures = ["sandbox", "atk_vs_bot"].flatMap((matchup) => {
  const variant = `missions-${matchup}`;
  return [
    reply("get", "/api/me/", me, { variant }),
    reply("get", "/api/rounds/{round_id}/", (asked) => round(Number(asked.params.round_id), matchup), { variant }),
    reply("get", "/api/rounds/{round_id}/attack/state/", (asked) => attackState(Number(asked.params.round_id), matchup), { variant }),
    reply("get", "/api/rounds/{round_id}/defence/state/", (asked) => defenceState(Number(asked.params.round_id), matchup), { variant }),
  ];
});
