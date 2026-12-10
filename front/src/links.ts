import type { Side } from "./panes/types";

export interface RoundAsk {
  problem?: number | null;
  matchup?: string;
  step?: string;
  attack?: string;
  defence?: string;
}

function askQuery({ problem, matchup, step, attack, defence }: RoundAsk): string {
  const query = new URLSearchParams();
  if (problem) query.set("problem", String(problem));
  if (matchup) query.set("matchup", matchup);
  if (step) query.set("step", step);
  if (attack) query.set("attack", attack);
  if (defence) query.set("defence", defence);
  const text = query.toString();
  return text ? `?${text}` : "";
}

export const to = {
  home: () => "/",
  login: (next?: string) => (next && next !== "/" && !next.startsWith("/login") ? `/login?next=${encodeURIComponent(next)}` : "/login"),
  signup: () => "/signup",
  password: () => "/password",
  access: () => "/access",
  records: () => "/records",
  record: (record: number) => `/records/${record}`,
  debrief: (round: number, side?: string) => `/rounds/${round}/debrief${side ? `?side=${side}` : ""}`,
  allocation: (allocation: number, ask: RoundAsk = {}) => `/allocations/${allocation}${askQuery(ask)}`,
  player: (round: number, side: Side) => `/rounds/${round}/${side}`,
  result: (round: number, side?: string) => `/rounds/${round}/result${side ? `?side=${side}` : ""}`,
  staffProblems: () => "/staff/problems",
  staffProblem: (id: number) => `/staff/problems/${id}`,
  staffWargames: () => "/staff/wargames",
  staffWargame: (id: string) => `/staff/wargames/${id}`,
  staffPostures: () => "/staff/postures",
  staffUsers: () => "/staff/users",
  staffRange: () => "/staff/range",
};
