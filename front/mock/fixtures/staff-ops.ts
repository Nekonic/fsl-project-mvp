import type { components } from "../../src/api/schema";
import { minutesFromNow, refuse, reply } from "../fixture";

type Account = components["schemas"]["Account"];
type SlotStanding = components["schemas"]["SlotStanding"];

const TEMPORARY_PASSWORD = "Xq3_vN8kLp2Rt9Wm";

const accounts: Account[] = [
  { username: "pending-one", email: "pending-one@example.com", approved: false, disabled: false, is_staff: false, joined: "2026-11-20T09:12:00Z" },
  { username: "admin", email: "admin@example.com", approved: true, disabled: false, is_staff: true, joined: "2026-10-02T08:00:00Z" },
  { username: "learner-one", email: "learner-one@example.com", approved: true, disabled: false, is_staff: false, joined: "2026-11-03T10:00:00Z" },
  { username: "learner-two", email: "learner-two@example.com", approved: true, disabled: false, is_staff: false, joined: "2026-11-03T11:00:00Z" },
  { username: "learner-three", email: "learner-three@example.com", approved: true, disabled: false, is_staff: false, joined: "2026-11-12T12:00:00Z" },
  { username: "learner-four", email: "learner-four@example.com", approved: false, disabled: true, is_staff: false, joined: "2026-11-14T09:30:00Z" },
];

function accountWith(username: string | undefined, approved: boolean): Account {
  const found: Account = accounts.find((account) => account.username === username) ?? accounts[0]!;
  return { ...found, approved };
}

const HOSTS = ["cr-infra", "cr-kali", "cr-target", "cr-waf"];

const STATE_OF_STATUS = { ACTIVE: "running", BUILD: "building", SHUTOFF: "off" } as const;

function standing(slot: number, wargame: string, status: keyof typeof STATE_OF_STATUS, failures: string[] = []): SlotStanding {
  return { slot, wargame, servers: HOSTS.map((host) => ({ host, server: `cr-slot-${slot}-${host.slice("cr-".length)}`, status, state: STATE_OF_STATUS[status] })), blocked: [], failures };
}

const SAID = {
  waf: "w1: cr-slot-3-waf: slot-boot: nginx: [emerg] unexpected end of file, expecting \";\" or \"}\" in /etc/nginx/conf.d/site.conf:7",
  target: "w2: cr-slot-6-target: 10.30.128.59:80 did not answer 2 s in a row within 600 s",
};

const FREE = { allocation: null, opened_by: null, expires_at: null };

const slots = [
  { slot: 1, wargame: "w1", allocation: 6, opened_by: "learner-one", expires_at: minutesFromNow(28), refill: { state: "idle", reason: "" } },
  { slot: 2, wargame: "w1", allocation: 7, opened_by: "learner-two", expires_at: minutesFromNow(11), refill: { state: "idle", reason: "" } },
  { slot: 3, wargame: "w1", ...FREE, refill: { state: "running", reason: SAID.waf } },
  { slot: 4, wargame: "w2", allocation: 9, opened_by: "admin", expires_at: minutesFromNow(30), refill: { state: "idle", reason: "" } },
  { slot: 5, wargame: "w2", ...FREE, refill: { state: "idle", reason: "" } },
  { slot: 6, wargame: "", ...FREE, refill: { state: "idle", reason: SAID.target } },
];

export const fixtures = [
  reply("get", "/api/staff/users/", () => accounts),
  reply("post", "/api/staff/users/", ({ body }) => {
    const username = body?.username ?? "";
    accounts.unshift({ username, email: "", approved: true, disabled: false, is_staff: false, joined: minutesFromNow(0) });
    return { username, temporary_password: TEMPORARY_PASSWORD };
  }, { status: 201 }),
  refuse("post", "/api/staff/users/", 400, [{ path: "username", code: "username_taken" }], { variant: "account-taken" }),
  reply("post", "/api/staff/users/{username}/password/", (asked) => ({ username: asked.params.username ?? "", temporary_password: TEMPORARY_PASSWORD })),
  reply("post", "/api/staff/users/{username}/approve/", (asked) => accountWith(asked.params.username, true)),
  reply("post", "/api/staff/users/{username}/disable/", (asked) => accountWith(asked.params.username, false)),
  refuse("post", "/api/staff/users/{username}/disable/", 409, [{ path: "", code: "own_account" }], { variant: "own-account" }),
  reply("delete", "/api/staff/users/{username}/", undefined),
  refuse("delete", "/api/staff/users/{username}/", 409, [{ path: "", code: "account_in_play" }], { variant: "account-in-play" }),
  reply("get", "/api/staff/blocks/", [
    { id: 11, kind: "address", value: "192.0.2.31", username: "admin", reason: "failures", failures: 10, created: minutesFromNow(-20), until: minutesFromNow(25) },
    { id: 12, kind: "address", value: "2001:db8:1:2::/64", username: "learner-three", reason: "failures", failures: 5, created: minutesFromNow(-10), until: minutesFromNow(12) },
  ]),
  reply("delete", "/api/staff/blocks/{block_id}/", undefined),

  reply("get", "/api/staff/range/", { slots }),
  reply("get", "/api/staff/range/pool/", {
    slots: [
      standing(1, "w1", "ACTIVE"),
      standing(2, "w1", "ACTIVE"),
      standing(3, "w1", "BUILD"),
      standing(4, "w2", "ACTIVE"),
      { ...standing(5, "w2", "ACTIVE"), servers: [...standing(5, "w2", "ACTIVE").servers.slice(1), ...standing(5, "w2", "SHUTOFF").servers.slice(0, 1)] },
      { slot: 6, wargame: "", servers: [], blocked: [], failures: [] },
    ],
  }),
  reply("post", "/api/staff/range/pool/", { slots }),
  reply("put", "/api/staff/wargames/{wargame_id}/ready-ranges/", { slots: 4, in_use: 2, most_kept_ready: 3, kept_ready: 1, vcpus: 4, ram_mb: 8192 }),
  reply("delete", "/api/staff/range/pool/", { removed: [{ kind: "stack", id: "cr-slot-3" }, { kind: "stack", id: "cr-slot-5" }] }),
  reply("delete", "/api/staff/range/leftovers/", { removed: [] }),
  reply("get", "/api/staff/range/fabric/", { present: ["cr-fabric-net", "cr-fabric-router"], clean: true, created: [] }),
  reply("post", "/api/staff/range/fabric/", { present: ["cr-fabric-net", "cr-fabric-router"], clean: true, created: [] }),
  reply("delete", "/api/staff/range/fabric/", { removed: [{ kind: "network", id: "cr-fabric-net" }, { kind: "router", id: "cr-fabric-router" }] }),

];
