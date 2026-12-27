import { fireEvent, render, screen, within } from "@testing-library/preact";
import { describe, expect, it, vi } from "vitest";
import { clock } from "../../format";
import { rememberWargames } from "../../wargame";
import { t } from "../../strings";
import { FakeEventSource, sayOn } from "../../testing/fakeEventSource";
import { json, nothing, refusal, serve, type Answer } from "../../testing/serve";
import { SignedIn } from "../../testing/signedIn";
import { Range } from "./Range";
import { Users } from "./Users";

type Answers = Record<string, Answer>;

const never = () => new Promise<Response>(() => undefined);

const served = (answers: Answers) => serve(answers, "", nothing).called;
const sent = (calls: string[]) => calls.filter((call) => !call.startsWith("GET"));

describe("the accounts", () => {
  const account = (username: string, more = {}) => ({ username, email: `${username}@example.com`, approved: true, disabled: false, is_staff: false, joined: "2026-01-02T00:00:00Z", ...more });
  const ACCOUNTS = [
    account("operator", { is_staff: true }), account("other-staff", { is_staff: true }), account("learner-one"),
    account("waiting-one", { approved: false }), account("disabled-one", { approved: false, disabled: true }),
  ];

  async function openAccounts(answers: Answers = {}) {
    const calls = served({ "GET /api/staff/users/": () => json(ACCOUNTS), ...answers });
    render(<SignedIn user="operator" staff><Users params={{}} /></SignedIn>);
    await screen.findByText("learner-one");
    return calls;
  }

  const row = (name: string) => within(screen.getByText(name).closest("tr")!);
  const actions = (name: string) => row(name).queryAllByRole("button").map((button) => button.textContent);
  const ACTIVE = [t("users.reset"), t("users.disable"), t("users.delete")];

  it("offer on each row what may be done to it, and nothing on the reader's own", async () => {
    await openAccounts();
    expect(Object.fromEntries(ACCOUNTS.map(({ username }) => [username, actions(username)]))).toEqual({
      "operator": [],
      "other-staff": [t("users.disable"), t("users.delete")],
      "learner-one": ACTIVE,
      "waiting-one": [t("users.approve"), t("users.reject")],
      "disabled-one": [t("users.enable"), t("users.delete")],
    });
    expect(row("disabled-one").getByText("disabled-one@example.com")).toBeTruthy();
  });

  it.each([["waiting-one", "users.approve"], ["disabled-one", "users.enable"]] as const)("let %s in with one press of %s", async (name, label) => {
    const call = `POST /api/staff/users/${name}/approve/`;
    const calls = await openAccounts({ [call]: () => json(account(name)) });
    fireEvent.click(row(name).getByText(t(label)));
    await vi.waitFor(() => expect(actions(name)).toEqual(ACTIVE));
    expect(sent(calls)).toEqual([call]);
  });

  it.each([
    ["users.disable", "learner-one", "POST /api/staff/users/learner-one/disable/", () => json(account("learner-one", { approved: false, disabled: true })),
      () => expect(actions("learner-one")).toEqual([t("users.enable"), t("users.delete")])],
    ["users.reset", "learner-one", "POST /api/staff/users/learner-one/password/", () => json({ username: "learner-one", temporary_password: "tmp-placeholder" }),
      () => expect([row("learner-one").getByText("tmp-placeholder"), row("learner-one").getByText(t("users.temporary_once"))].every(Boolean)).toBe(true)],
    ["users.delete", "learner-one", "DELETE /api/staff/users/learner-one/", () => json(undefined, 204),
      () => expect(screen.queryByText("learner-one")).toBeNull()],
    ["users.reject", "waiting-one", "DELETE /api/staff/users/waiting-one/", () => json(undefined, 204),
      () => expect(screen.queryByText("waiting-one")).toBeNull()],
  ] as const)("take %s only on a second press, and show what came of it", async (label, name, call, answer, after) => {
    const calls = await openAccounts({ [call]: answer });
    fireEvent.click(row(name).getByText(t(label)));
    expect(sent(calls)).toEqual([]);
    expect(row(name).queryByText(t("users.delete_warning")) !== null).toBe(label === "users.delete");
    fireEvent.click(row(name).getByText(t(`${label}_confirm`)));
    await vi.waitFor(after);
    expect(sent(calls)).toEqual([call]);
  });

  it("take a new one by its name alone, shown with its temporary password, or say why it was refused", async () => {
    let held = ACCOUNTS;
    const calls = await openAccounts({
      "GET /api/staff/users/": () => json(held),
      "POST /api/staff/users/": (body) => {
        const { username } = body as { username: string };
        if (username === "learner-one") return refusal(400, "username_taken", "username");
        held = [account(username, { email: "" }), ...held];
        return json({ username, temporary_password: "tmp-placeholder" }, 201);
      },
    });
    const name = screen.getByLabelText<HTMLInputElement>(t("auth.username"));
    const add = (username: string) => {
      fireEvent.input(name, { target: { value: username } });
      fireEvent.submit(name.closest("form")!);
    };
    add("learner-one");
    await screen.findByText(t("error.username_taken"));
    add(" newcomer ");
    await vi.waitFor(() => expect(row("newcomer").getByText("tmp-placeholder")).toBeTruthy());
    expect([name.value, screen.queryByText(t("error.username_taken")), actions("newcomer")]).toEqual(["", null, [t("users.disable"), t("users.delete")]]);
    expect(sent(calls)).toEqual(["POST /api/staff/users/", "POST /api/staff/users/"]);
  });

  it("keep a new one with its temporary password when the list cannot be read again", async () => {
    let reads = 0;
    await openAccounts({
      "GET /api/staff/users/": () => (reads++ ? refusal(503, "unavailable") : json(ACCOUNTS)),
      "POST /api/staff/users/": () => json({ username: "newcomer", temporary_password: "tmp-placeholder" }, 201),
    });
    const name = screen.getByLabelText<HTMLInputElement>(t("auth.username"));
    fireEvent.input(name, { target: { value: "newcomer" } });
    fireEvent.submit(name.closest("form")!);
    await screen.findByText(t("error.unavailable"));
    expect(row("newcomer").getByText("tmp-placeholder")).toBeTruthy();
  });

  it("keep an account that could not be deleted, with the reason in its row", async () => {
    await openAccounts({ "DELETE /api/staff/users/learner-one/": () => refusal(409, "account_in_play") });
    fireEvent.click(row("learner-one").getByText(t("users.delete")));
    fireEvent.click(row("learner-one").getByText(t("users.delete_confirm")));
    await vi.waitFor(() => expect(row("learner-one").getByText(t("error.account_in_play"))).toBeTruthy());
  });

  it("list the blocked sign-ins, each lifted with one press or kept with the reason", async () => {
    const block = (id: number, value: string) => ({ id, kind: "address", value, username: "learner-one", failures: 5, until: "2026-01-02T00:10:00Z" });
    const calls = await openAccounts({
      "GET /api/staff/blocks/": () => json([block(3, "10.0.0.3"), block(4, "10.0.0.4")]),
      "DELETE /api/staff/blocks/3/": () => json(undefined, 204),
      "DELETE /api/staff/blocks/4/": () => refusal(404, "not_found"),
    });
    await screen.findByText("10.0.0.3");
    fireEvent.click(row("10.0.0.3").getByText(t("users.unblock")));
    fireEvent.click(row("10.0.0.4").getByText(t("users.unblock")));
    await vi.waitFor(() => expect(screen.queryByText("10.0.0.3")).toBeNull());
    await vi.waitFor(() => expect(row("10.0.0.4").getByText(t("error.not_found"))).toBeTruthy());
    expect(sent(calls)).toEqual(["DELETE /api/staff/blocks/3/", "DELETE /api/staff/blocks/4/"]);
  });
});

describe("the ranges", () => {
  const slot = (number: number, more = {}) => ({ slot: number, wargame: "w1", allocation: null as number | null, opened_by: null as string | null, expires_at: null as string | null, refill: { state: "idle", reason: "" }, ...more });
  const standing = (number: number, servers: object[] = []) => ({ slot: number, wargame: "w1", servers, blocked: [] as string[], failures: [] as string[] });
  const rangeOf = (slots: object[], answers: Answers = {}) => ({
    "GET /api/staff/range/": () => json({ slots }),
    "GET /api/staff/range/pool/": () => json({ slots: [] }),
    "GET /api/staff/range/fabric/": () => json({ clean: true, present: [], created: [] }),
    ...answers,
  });
  const cells = () => [...document.querySelectorAll("tbody tr")].map((line) => [...line.querySelectorAll("td")].map((cell) => cell.textContent));

  it("show which wargame each is of, its state, who holds it until when and only the servers that do not run, and leave out a place with nothing in it", async () => {
    const running = { host: "host-one", server: "one", status: "ACTIVE", state: "running" };
    const off = { host: "host-two", server: "two", status: "SHUTOFF", state: "off" };
    served(rangeOf([slot(1, { allocation: 895, opened_by: "learner-one", expires_at: "2026-01-02T03:04:05Z" }), slot(2), slot(3, { refill: { state: "running", reason: "" } }), slot(4, { refill: { state: "failed", reason: "no host" } }), slot(5, { wargame: "" }), slot(6, { refill: { state: "deleting", reason: "" } })], {
      "GET /api/staff/range/pool/": () => json({ slots: [standing(1, [running]), standing(2, [running, off]), standing(3, [off]), { ...standing(4), blocked: ["a port is held"] }, standing(5), standing(6, [off])] }),
    }));
    render(<Range params={{}} />);
    await screen.findByText("host-two");
    expect(cells()).toEqual([
      ["w1", t("range.slot_state.allocated"), "learner-one", "12:04", t("lobby.close")],
      ["w1", `${t("range.slot_state.idle")}host-two ${t("server_state.off")}`, "", "", ""],
      ["w1", t("range.slot_state.running"), "", "", ""],
      ["w1", `${t("range.slot_state.failed")}a port is heldno host`, "", "", ""],
      ["w1", t("range.slot_state.deleting"), "", "", ""],
    ]);
    expect(screen.getAllByText("w1")[0]!.closest("a")?.getAttribute("href")).toBe("/allocations/895");
  });

  it("name the wargame whose version is being checked, not the tag of its stack", async () => {
    rememberWargames([{ id: "w8", name: "Wiki" }]);
    served(rangeOf([slot(1, { wargame: "w8.check1", allocation: 9, opened_by: "operator" })]));
    render(<Range params={{}} />);
    await screen.findByText(t("range.slot_state.allocated"));
    expect(cells().map((row) => row[0])).toEqual(["w8 Wiki"]);
  });

  it("read the names again when a range of a wargame made meanwhile appears", async () => {
    const names = [{ id: "w1", name: "Board" }];
    const slots = [slot(1)];
    const calls = served(rangeOf(slots, { "GET /api/staff/wargames/": () => json([...names]) }));
    render(<Range params={{}} />);
    await screen.findByText("w1 Board");
    expect(calls.filter((call) => call === "GET /api/staff/wargames/")).toHaveLength(1);
    names.push({ id: "w9", name: "Wiki" });
    slots.push(slot(2, { wargame: "w9.check1" }));
    sayOn("/api/staff/range/stream/", { settled: false });
    await screen.findByText("w9 Wiki");
    expect(calls.filter((call) => call === "GET /api/staff/wargames/")).toHaveLength(2);
  });

  it("show why the last build failed in the box's own words, also once its stack is gone or is being built again", async () => {
    const reason = "w1: cr-slot-4-target: 10.0.0.9:80 did not answer";
    served(rangeOf([slot(1, { refill: { state: "failed", reason } }), slot(2, { wargame: "", refill: { state: "idle", reason } }),
      slot(3, { refill: { state: "running", reason } }), slot(4, { allocation: 7, refill: { state: "running", reason } })]));
    render(<Range params={{}} />);
    await screen.findByText(t("range.slot_state.running"));
    expect(cells().map((row) => row[1])).toEqual([
      `${t("range.slot_state.failed")}${reason}`, `${t("range.slot_state.failed")}${reason}`,
      `${t("range.slot_state.running")}${t("range.last_failure")}${reason}`, `${t("range.slot_state.allocated")}${t("range.last_failure")}${reason}`,
    ]);
  });

  it.each([
    ["are still being read", never, false],
    ["cannot be read", () => refusal(503, "range_unavailable"), true],
  ])("are shown when their servers %s, with the reason when there is one", async (_what, pool, said) => {
    served(rangeOf([slot(1)], { "GET /api/staff/range/pool/": pool }));
    render(<Range params={{}} />);
    await vi.waitFor(() => expect(cells()).toEqual([["w1", t("range.slot_state.idle")]]));
    await vi.waitFor(() => expect(document.body.textContent!.includes(t("error.range_unavailable"))).toBe(said));
  });

  it("are returned from their row on a second press, whoever holds them, or say there why not", async () => {
    const slots = [slot(1, { allocation: 895, opened_by: "learner-one" }), slot(2, { allocation: 896, opened_by: "learner-two" })];
    const calls = served(rangeOf(slots, {
      "POST /api/allocations/895/close/": () => {
        Object.assign(slots[0]!, slot(1, { refill: { state: "running", reason: "" } }));
        return json({ closed: "2026-01-02T03:04:05Z" });
      },
      "POST /api/allocations/896/close/": () => refusal(503, "range_unavailable"),
    }));
    render(<Range params={{}} />);
    const row = (name: string) => within(screen.getByText(name).closest("tr")!);
    await screen.findByText("learner-one");
    for (const name of ["learner-one", "learner-two"]) fireEvent.click(row(name).getByText(t("lobby.close")));
    expect(sent(calls)).toEqual([]);
    fireEvent.click(row("learner-one").getByText(t("lobby.close_confirm")));
    await vi.waitFor(() => expect(cells()[0]).toEqual(["w1", t("range.slot_state.running"), "", "", ""]));
    fireEvent.click(row("learner-two").getByText(t("lobby.close_confirm")));
    await vi.waitFor(() => expect(row("learner-two").getByText(t("error.range_unavailable"))).toBeTruthy());
    expect(sent(calls)).toEqual(["POST /api/allocations/895/close/", "POST /api/allocations/896/close/"]);
  });

  it.each([
    ["fill", "POST /api/staff/range/pool/", false, t("range.op_done.fill", { count: 1 })],
    ["empty", "DELETE /api/staff/range/pool/", true, t("range.op_done.empty")],
    ["leftovers", "DELETE /api/staff/range/leftovers/", true, t("range.op_done.leftovers")],
    ["fabric_build", "POST /api/staff/range/fabric/", false, t("range.op_done.fabric_build")],
    ["fabric_remove", "DELETE /api/staff/range/fabric/", true, t("range.op_done.fabric_remove")],
  ] as const)("take the operation %s as %s, asked about first: %s", async (operation, call, asks, done) => {
    const slots = [slot(1, { refill: { state: "running", reason: "" } }), slot(2)];
    const calls = served(rangeOf(slots, {
      [call]: () => (call.startsWith("DELETE") ? json(undefined, 204) : json(operation === "fill" ? { slots } : { clean: false, present: [], created: [] })),
    }));
    const answers = asks ? [false, true] : [];
    const asked = vi.fn((_question: string) => answers.shift()!);
    vi.stubGlobal("confirm", asked);
    render(<Range params={{}} />);
    const button = await screen.findByText(t(`range.op.${operation}`));
    if (asks) {
      fireEvent.click(button);
      await new Promise((resolve) => setTimeout(resolve, 10));
      expect(sent(calls)).toEqual([]);
    }
    fireEvent.click(button);
    expect(await screen.findByText(done)).toBeTruthy();
    expect(sent(calls)).toEqual([call]);
    expect(asked.mock.calls).toEqual(asks ? [[t(`range.confirm.${operation}`)], [t(`range.confirm.${operation}`)]] : []);
  });

  it("are read again when the stream tells of a change, the servers only when a slot's state changed, and not on a timer", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval", "Date"] });
    const slots = [slot(1, { refill: { state: "running", reason: "" } })];
    const calls = served(rangeOf(slots));
    const page = render(<Range params={{}} />);
    const reads = () => ["GET /api/staff/range/", "GET /api/staff/range/pool/"].map((read) => calls.filter((call) => call === read).length);
    const tell = async () => {
      sayOn("/api/staff/range/stream/", { settled: false });
      await vi.advanceTimersByTimeAsync(500);
    };
    await vi.advanceTimersByTimeAsync(60_000);
    const [ranges, pools] = reads() as [number, number];
    expect(ranges).toBe(1);
    await tell();
    expect(reads()).toEqual([2, pools]);
    slots[0]!.refill.state = "idle";
    await tell();
    expect(reads()).toEqual([3, pools + 1]);
    page.unmount();
    expect(FakeEventSource.at("/api/staff/range/stream/").every((one) => one.closed)).toBe(true);
  });

  it("are read once more when the deadline shown has passed, which the open page of its holder moves with no word on the stream", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval", "Date"] });
    const heldUntil = (minutes: number) => slot(1, { allocation: 895, opened_by: "learner-one", expires_at: new Date(Date.now() + minutes * 60_000).toISOString() });
    const slots = [heldUntil(10)];
    const calls = served(rangeOf(slots));
    render(<Range params={{}} />);
    const reads = () => calls.filter((call) => call === "GET /api/staff/range/").length;
    slots[0] = heldUntil(35);
    await vi.advanceTimersByTimeAsync(9 * 60_000);
    expect(reads()).toBe(1);
    await vi.advanceTimersByTimeAsync(2 * 60_000);
    expect([reads(), cells()[0]![3]]).toEqual([2, clock(slots[0]!.expires_at)]);
  });
});
