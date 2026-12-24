import type { components } from "../../src/api/schema";
import { minutesFromNow, reply } from "../fixture";
import { problems } from "./home";
import { COMMUNITY } from "../wargames";

export const topology: components["schemas"]["Topology"] = {"edges": [{"id": "link:sensor:cr-ids:switch:dmz", "kind": "link", "source": "sensor:cr-ids", "target": "switch:dmz"}, {"address": "121.134.88.42", "id": "link:router:switch:internet", "kind": "link", "source": "router", "target": "switch:internet"}, {"address": "10.30.0.1", "id": "link:router:switch:dmz", "kind": "link", "source": "router", "target": "switch:dmz"}, {"address": "", "id": "link:kali:switch:internet", "kind": "link", "source": "kali", "target": "switch:internet"}, {"address": "10.30.0.247", "id": "link:waf:switch:dmz", "kind": "link", "source": "waf", "target": "switch:dmz"}, {"address": "10.30.128.247", "end": [0, -26], "id": "link:waf:switch:web", "kind": "link", "route": [[762, 404], [170, 404]], "source": "waf", "start": [22, 26], "target": "switch:web"}, {"address": "172.29.0.12", "end": [0, -26], "id": "link:waf:switch:mgmt", "kind": "link", "route": [[718, 344], [0, 344]], "source": "waf", "start": [-22, 26], "target": "switch:mgmt"}, {"address": "172.29.0.10", "id": "link:log-server:switch:mgmt", "kind": "link", "source": "log-server", "target": "switch:mgmt"}, {"address": "10.30.128.59", "id": "link:w1.range.fsl.aps.or.kr:switch:web", "kind": "link", "source": "w1.range.fsl.aps.or.kr", "target": "switch:web"}], "nodes": [{"id": "switch:internet", "kind": "switch", "x": 170, "y": 0, "zone": "internet"}, {"id": "switch:dmz", "kind": "switch", "x": 570, "y": 0, "zone": "dmz"}, {"id": "switch:web", "kind": "switch", "x": 170, "y": 520, "zone": "web"}, {"id": "switch:mgmt", "kind": "switch", "x": 0, "y": 520, "zone": "mgmt"}, {"id": "sensor:cr-ids", "kind": "sensor", "label": "below", "x": 570, "y": 200, "zone": "dmz"}, {"id": "router", "kind": "router", "label": "below", "name": "router", "x": 386, "y": 0, "zones": ["internet", "dmz"]}, {"id": "kali", "kind": "kali", "label": "below", "name": "kali", "x": 0, "y": 0, "zones": ["internet"]}, {"id": "waf", "kind": "waf", "label": "below", "name": "waf", "x": 740, "y": 0, "zones": ["dmz", "web", "mgmt"]}, {"id": "log-server", "kind": "logs", "label": "below", "name": "log-server", "x": -170, "y": 520, "zones": ["mgmt"]}, {"id": "w1.range.fsl.aps.or.kr", "kind": "server", "label": "below", "name": "w1.range.fsl.aps.or.kr", "x": 346, "y": 520, "zones": ["web"]}, {"id": "address:router:switch:dmz", "kind": "address", "label": "right", "text": "10.30.0.1", "x": 418, "y": -13}, {"id": "address:waf:switch:dmz", "kind": "address", "label": "left", "text": "10.30.0.247", "x": 708, "y": -13}, {"id": "address:waf:switch:web", "kind": "address", "label": "right", "text": "10.30.128.247", "x": 768, "y": 68}, {"id": "address:waf:switch:mgmt", "kind": "address", "label": "left", "text": "172.29.0.12", "x": 712, "y": 68}, {"id": "address:log-server:switch:mgmt", "kind": "address", "label": "right", "text": "172.29.0.10", "x": -138, "y": 507}, {"id": "address:w1.range.fsl.aps.or.kr:switch:web", "kind": "address", "label": "left", "text": "10.30.128.59", "x": 314, "y": 507}], "zones": [{"box": [-56, -56, 226, 85], "caption": "internet", "id": "internet", "shift": 0, "subnet": ""}, {"box": [514, -56, 892, 285], "caption": "dmz", "id": "dmz", "shift": 0, "subnet": "10.30.0.0/24"}, {"box": [114, 464, 444, 605], "caption": "web", "id": "web", "shift": 28, "subnet": "10.30.128.0/24"}, {"box": [-226, 464, 56, 605], "caption": "mgmt", "id": "mgmt", "shift": -26, "subnet": "172.29.0.0/24"}]};

export const attackTopology: components["schemas"]["Topology"] = {"edges": [{"address": "121.134.88.42", "id": "link:router:switch:internet", "kind": "link", "source": "router", "target": "switch:internet"}, {"address": "10.30.0.1", "id": "link:router:switch:dmz", "kind": "link", "source": "router", "target": "switch:dmz"}, {"address": "5.188.10.10", "id": "link:kali:switch:internet", "kind": "link", "more": 29, "source": "kali", "target": "switch:internet"}, {"address": "10.30.0.247", "id": "link:waf:switch:dmz", "kind": "link", "source": "waf", "target": "switch:dmz"}, {"address": "10.30.128.247", "end": [0, -26], "id": "link:waf:switch:web", "kind": "link", "route": [[762, 404], [170, 404]], "source": "waf", "start": [22, 26], "target": "switch:web"}, {"address": "10.30.128.59", "id": "link:w1.range.fsl.aps.or.kr:switch:web", "kind": "link", "source": "w1.range.fsl.aps.or.kr", "target": "switch:web"}], "nodes": [{"id": "switch:internet", "kind": "switch", "x": 170, "y": 0, "zone": "internet"}, {"id": "switch:dmz", "kind": "switch", "x": 570, "y": 0, "zone": "dmz"}, {"id": "switch:web", "kind": "switch", "x": 170, "y": 520, "zone": "web"}, {"id": "router", "kind": "router", "label": "below", "name": "router", "x": 386, "y": 0, "zones": ["internet", "dmz"]}, {"id": "kali", "kind": "kali", "label": "below", "name": "kali", "x": 0, "y": 0, "zones": ["internet"]}, {"id": "waf", "kind": "waf", "label": "below", "name": "waf", "x": 740, "y": 0, "zones": ["dmz", "web"]}, {"id": "w1.range.fsl.aps.or.kr", "kind": "server", "label": "below", "name": "w1.range.fsl.aps.or.kr", "x": 346, "y": 520, "zones": ["web"]}, {"id": "address:router:switch:dmz", "kind": "address", "label": "right", "text": "10.30.0.1", "x": 418, "y": -13}, {"id": "address:waf:switch:dmz", "kind": "address", "label": "left", "text": "10.30.0.247", "x": 708, "y": -13}, {"id": "address:waf:switch:web", "kind": "address", "label": "right", "text": "10.30.128.247", "x": 768, "y": 68}, {"id": "address:w1.range.fsl.aps.or.kr:switch:web", "kind": "address", "label": "left", "text": "10.30.128.59", "x": 314, "y": 507}], "zones": [{"box": [-56, -56, 226, 85], "caption": "internet", "id": "internet", "shift": 0, "subnet": ""}, {"box": [514, -56, 892, 285], "caption": "dmz", "id": "dmz", "shift": 0, "subnet": "10.30.0.0/24"}, {"box": [114, 464, 444, 605], "caption": "web", "id": "web", "shift": 28, "subnet": "10.30.128.0/24"}]};

const started = minutesFromNow(-20);
const endsAt = minutesFromNow(10);

const runningRound = {
  round: 41, allocation: 12, wargame: "w1", wargame_shown: COMMUNITY, problem: null, matchup: "pvp", phase: "running" as const, ending: false, starting_since: null as string | null,
  players: [
    { side: "attack" as const, client: "human" as const, username: "learner-two", bot_name: "", step: "", bot_run: null, left_of_round_s: null },
    { side: "defence" as const, client: "human" as const, username: "learner-one", bot_name: "", step: "", bot_run: null, left_of_round_s: null },
  ],
  started, ends_at: endsAt, ended: null, end_reason: "", ended_by: "", ended_by_role: "" as "" | "opener" | "staff", operated: true, opened_by: "learner-one" as string | null, judge_at: null as string | null,
};

export const fixtures = [
  reply("get", "/api/rounds/{round_id}/", (asked) => ({ ...runningRound, round: Number(asked.params.round_id) })),
  reply("get", "/api/rounds/{round_id}/", (asked) => ({
    ...runningRound, round: Number(asked.params.round_id), phase: "ended" as const, ended: minutesFromNow(-1), end_reason: "ended_by_operator",
    ended_by: "learner-one", ended_by_role: "opener" as const,
  }), { variant: "ended" }),
  reply("get", "/api/rounds/{round_id}/", (asked) => ({
    ...runningRound, round: Number(asked.params.round_id), phase: "ended" as const, ended: minutesFromNow(-0.5), end_reason: "all_objectives_lost",
    judge_at: new Date(Date.now() + 95_000).toISOString(),
  }), { variant: "r32-judging" }),
  reply("get", "/api/rounds/{round_id}/", (asked) => ({
    ...runningRound, round: Number(asked.params.round_id), phase: "running" as const, ending: true, end_reason: "forfeit_attack",
    ended_by: "learner-two", ended_by_role: "opener" as const,
  }), { variant: "r34-forfeit" }),
  reply("get", "/api/rounds/{round_id}/", (asked) => ({
    ...runningRound, round: Number(asked.params.round_id), phase: "starting" as const, started: null, starting_since: minutesFromNow(-0.05), ends_at: null, operated: false,
  }), { variant: "r36-waiting" }),
  reply("get", "/api/rounds/{round_id}/", (asked) => ({
    ...runningRound, round: Number(asked.params.round_id), ends_at: minutesFromNow(-0.1), ending: true,
  }), { variant: "r36-timeout" }),
  reply("get", "/api/rounds/{round_id}/", (asked) => ({
    ...runningRound, round: Number(asked.params.round_id), matchup: "sandbox",
    players: runningRound.players.map((player) => ({ ...player, username: "learner-two" })),
  }), { variant: "sandbox-running" }),
  reply("get", "/api/rounds/{round_id}/events/", (asked) => ({ events: [], next: Number(asked.query.get("after") ?? 0), more: false, judged: false })),
  reply("get", "/api/rounds/{round_id}/topology/", topology),
  reply("get", "/api/rounds/{round_id}/topology/", attackTopology, { variant: "learner" }),
  reply("post", "/api/allocations/{allocation_id}/heartbeat/", { expires_at: minutesFromNow(30) }),
  reply("get", "/api/problems/{problem_id}/", (asked) => ({
    ...(problems.find((problem) => problem.id === Number(asked.params.problem_id)) ?? problems[0]!), body: "Placeholder body",
  })),
  reply("post", "/api/rounds/{round_id}/attack/forfeit/", { ended: minutesFromNow(0), reason: "forfeit_attack" }),
  reply("post", "/api/rounds/{round_id}/defence/forfeit/", { ended: minutesFromNow(0), reason: "forfeit_defence" }),
];
