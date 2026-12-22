import { fireEvent, render, screen, within } from "@testing-library/preact";
import { describe, expect, it, vi } from "vitest";
import { SessionContext } from "../../api/hooks";
import { t } from "../../strings";
import { FakeEventSource, sayOn } from "../../testing/fakeEventSource";
import { Range } from "./Range";
import { Users } from "./Users";

type Answers = Record<string, () => Response | Promise<Response>>;

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

const never = () => new Promise<Response>(() => undefined);
const refusal = (status: number, code: string) => json(status, { errors: [{ path: "", code, params: { retry_after: 5 } }] });

function serve(answers: Answers): string[] {
  document.cookie = "cr_csrf=token";
  const calls: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const call = `${init?.method ?? "GET"} ${String(input)}`;
    calls.push(call);
    return answers[call]?.() ?? json(200, []);
  }));
  return calls;
}

const sent = (calls: string[]) => calls.filter((call) => !call.startsWith("GET"));

describe("the accounts", () => {
  const account = (username: string, more = {}) => ({ username, email: `${username}@example.com`, approved: true, disabled: false, is_staff: false, joined: "2026-01-02T00:00:00Z", ...more });
  const ACCOUNTS = [
    account("operator", { is_staff: true }), account("other-staff", { is_staff: true }), account("learner-one"),
    account("waiting-one", { approved: false }), account("disabled-one", { approved: false, disabled: true }),
  ];

  async function openAccounts(answers: Answers = {}) {
    const calls = serve({ "GET /api/staff/users/": () => json(200, ACCOUNTS), ...answers });
    render(
      <SessionContext.Provider value={{ me: { user: "operator", approved: true, is_staff: true, must_change_password: false }, loading: false, reload: () => undefined, signedIn: () => undefined }}>
        <Users params={{}} />
      </SessionContext.Provider>,
    );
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
    const calls = await openAccounts({ [call]: () => json(200, account(name)) });
    fireEvent.click(row(name).getByText(t(label)));
    await vi.waitFor(() => expect(actions(name)).toEqual(ACTIVE));
    expect(sent(calls)).toEqual([call]);
  });

  it.each([
    ["users.disable", "learner-one", "POST /api/staff/users/learner-one/disable/", () => json(200, account("learner-one", { approved: false, disabled: true })),
      () => expect(actions("learner-one")).toEqual([t("users.enable"), t("users.delete")])],
    ["users.reset", "learner-one", "POST /api/staff/users/learner-one/password/", () => json(200, { username: "learner-one", temporary_password: "tmp-placeholder" }),
      () => expect(row("learner-one").getByText("tmp-placeholder")).toBeTruthy()],
    ["users.delete", "learner-one", "DELETE /api/staff/users/learner-one/", () => new Response(null, { status: 204 }),
      () => expect(screen.queryByText("learner-one")).toBeNull()],
    ["users.reject", "waiting-one", "DELETE /api/staff/users/waiting-one/", () => new Response(null, { status: 204 }),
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

  it("keep an account that could not be deleted, with the reason in its row", async () => {
    await openAccounts({ "DELETE /api/staff/users/learner-one/": () => refusal(409, "account_in_play") });
    fireEvent.click(row("learner-one").getByText(t("users.delete")));
    fireEvent.click(row("learner-one").getByText(t("users.delete_confirm")));
    await vi.waitFor(() => expect(row("learner-one").getByText(t("error.account_in_play"))).toBeTruthy());
  });

  it("list the blocked sign-ins, each lifted with one press or kept with the reason", async () => {
    const block = (id: number, value: string) => ({ id, kind: "address", value, username: "learner-one", failures: 5, until: "2026-01-02T00:10:00Z" });
    const calls = await openAccounts({
      "GET /api/staff/blocks/": () => json(200, [block(3, "10.0.0.3"), block(4, "10.0.0.4")]),
      "DELETE /api/staff/blocks/3/": () => new Response(null, { status: 204 }),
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
  const slot = (number: number, more = {}) => ({ slot: number, wargame: "w1", allocation: null as number | null, refill: { state: "idle", reason: "" }, ...more });
  const standing = (number: number, servers: object[] = []) => ({ slot: number, wargame: "w1", servers, blocked: [] as string[], failures: [] as string[] });
  const rangeOf = (slots: object[], answers: Answers = {}) => ({
    "GET /api/staff/range/": () => json(200, { slots }),
    "GET /api/staff/range/pool/": () => json(200, { slots: [] }),
    "GET /api/staff/range/fabric/": () => json(200, { clean: true, present: [], created: [] }),
    ...answers,
  });
  const cells = () => [...document.querySelectorAll("tbody tr")].map((line) => [...line.querySelectorAll("td")].slice(1).map((cell) => cell.textContent));

  it("show what is in each slot, and leave a slot with nothing in it blank", async () => {
    const server = { host: "host-one", server: "one", status: "ACTIVE", state: "running" };
    serve(rangeOf([slot(1, { allocation: 895 }), slot(2), slot(3, { refill: { state: "running", reason: "" } }), slot(4, { refill: { state: "failed", reason: "no host" } }), slot(5, { wargame: "" })], {
      "GET /api/staff/range/pool/": () => json(200, { slots: [standing(1, [server]), standing(2), standing(3, [server]), { ...standing(4), blocked: ["a port is held"] }, standing(5)] }),
    }));
    render(<Range params={{}} />);
    await screen.findByText("host-one");
    expect(cells()).toEqual([
      ["w1", t("range.slot_state.allocated"), t("allocation.name", { allocation: 895 }), `host-one ${t("server_state.running")}`],
      ["w1", t("range.slot_state.idle"), "", ""],
      ["w1", t("range.slot_state.running"), "", ""],
      ["w1", `${t("range.slot_state.failed")}a port is heldno host`, "", ""],
      ["", "", "", ""],
    ]);
    expect(screen.getByText(t("allocation.name", { allocation: 895 })).closest("a")?.getAttribute("href")).toBe("/allocations/895");
  });

  it.each([
    ["are still being read", never, t("range.servers_reading"), t("error.range_unavailable")],
    ["cannot be read", () => refusal(503, "range_unavailable"), t("error.range_unavailable"), t("range.servers_reading")],
  ])("show the slots when their servers %s, and say so", async (_what, pool, said, unsaid) => {
    serve(rangeOf([slot(1)], { "GET /api/staff/range/pool/": pool }));
    render(<Range params={{}} />);
    await vi.waitFor(() => expect(document.body.textContent).toContain(said));
    expect(cells()[0]![1]).toBe(t("range.slot_state.idle"));
    expect(document.body.textContent).not.toContain(unsaid);
  });

  it.each([
    ["fill", "POST /api/staff/range/pool/", false, t("range.op_done.fill", { count: 1 })],
    ["empty", "DELETE /api/staff/range/pool/", true, t("range.op_done.empty")],
    ["leftovers", "DELETE /api/staff/range/leftovers/", true, t("range.op_done.leftovers")],
    ["fabric_build", "POST /api/staff/range/fabric/", false, t("range.op_done.fabric_build")],
    ["fabric_remove", "DELETE /api/staff/range/fabric/", true, t("range.op_done.fabric_remove")],
  ] as const)("take the operation %s as %s, asked about first: %s", async (operation, call, asks, done) => {
    const slots = [slot(1, { refill: { state: "running", reason: "" } }), slot(2)];
    const calls = serve(rangeOf(slots, {
      [call]: () => (call.startsWith("DELETE") ? new Response(null, { status: 204 }) : json(200, operation === "fill" ? { slots } : { clean: false, present: [], created: [] })),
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
    const calls = serve(rangeOf(slots));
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
});
