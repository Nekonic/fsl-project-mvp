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

export interface WargameAsk {
  tab?: string;
  problem?: number | string | null;
}

function wargameQuery({ tab, problem }: WargameAsk): string {
  const query = new URLSearchParams();
  if (tab && tab !== "site") query.set("tab", tab);
  if (problem) query.set("problem", String(problem));
  const text = query.toString();
  return text ? `?${text}` : "";
}

export const to = {
  home: () => "/",
  problem: (problem: number) => `/?problem=${problem}`,
  login: (next?: string) => (next && next !== "/" && !next.startsWith("/login") ? `/login?next=${encodeURIComponent(next)}` : "/login"),
  signup: () => "/signup",
  password: (next?: string | null) => (next ? `/password?next=${encodeURIComponent(next)}` : "/password"),
  records: () => "/records",
  record: (record: number) => `/records/${record}`,
  allocation: (allocation: number, ask: RoundAsk = {}) => `/allocations/${allocation}${askQuery(ask)}`,
  player: (round: number, side: Side) => `/rounds/${round}/${side}`,
  logs: (round: number) => `/rounds/${round}/defence#kibana`,
  result: (round: number, side?: string) => `/rounds/${round}/result${side ? `?side=${side}` : ""}`,
  staff: () => "/staff",
  staffWargames: () => "/staff/wargames",
  staffWargame: (id: string, ask: WargameAsk = {}) => `/staff/wargames/${id}${wargameQuery(ask)}`,
  staffUsers: () => "/staff/users",
  staffRange: () => "/staff/range",
};
