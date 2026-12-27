import { useEffect, useRef, useState } from "preact/hooks";
import { api, ApiError, type Schemas } from "../../api/client";
import { useResource, useRowAction } from "../../api/hooks";
import { serverNow } from "../../api/serverClock";
import { watchRange } from "../../api/watch";
import { clock } from "../../format";
import { to } from "../../links";
import type { PageProps } from "../../routes";
import { StaffPage } from "../../shell/StaffPage";
import { rememberWargames, wargameName } from "../../wargame";
import { errorText, t, tFor } from "../../strings";
import { Badge, Button, Card, ConfirmButton, ErrorNotice, Loading, Row, Stack, Table, Text, type Column, type TextTone, IdentityCell, RowActions, ServerStates, OpRow } from "../../ui";

type SlotLine = Schemas["SlotLine"];
type SlotStanding = Schemas["SlotStanding"];
type Server = Schemas["Server"];
type Fabric = Schemas["Fabric"];

const PAST_DEADLINE_MS = 1_000;
const CLOSE_COLUMN_WIDTH = "12rem";

type SlotState = "allocated" | "idle" | "running" | "deleting" | "failed" | "empty";

const SLOT_TONE: Record<Exclude<SlotState, "running" | "deleting" | "empty">, TextTone> = { allocated: "info", idle: "ok", failed: "danger" };
const SERVER_TONE: Partial<Record<Server["state"], TextTone>> = { setting_up: "warn", building: "warn", failed: "danger" };

function slotStateOf(slot: SlotLine): SlotState {
  if (slot.allocation !== null) return "allocated";
  if (slot.refill.state === "running" || slot.refill.state === "deleting" || slot.refill.state === "failed") return slot.refill.state;
  if (slot.wargame) return "idle";
  return slot.refill.reason ? "failed" : "empty";
}

function WargameName({ slot }: { slot: SlotLine }) {
  const name = wargameName(slot.wargame.split(".")[0]!);
  if (slot.allocation === null) return <Text strong tone="heading">{name}</Text>;
  return <Button tone="link" small href={to.allocation(slot.allocation)}>{name}</Button>;
}

function ServersNotRunning({ standing }: { standing: SlotStanding | undefined }) {
  const stopped = (standing?.servers ?? []).filter((server) => server.state !== "running");
  if (!stopped.length) return null;
  return <ServerStates servers={stopped.map((server) => ({ host: server.host, tone: SERVER_TONE[server.state], state: tFor("server_state", server.state) }))} />;
}

function SlotProblems({ standing, slot }: { standing: SlotStanding | undefined; slot: SlotLine }) {
  const { state, reason } = slot.refill;
  const earlier = reason && state !== "failed" && slotStateOf(slot) !== "failed";
  const lines = [...(standing?.blocked ?? []), ...(standing?.failures ?? [])];
  if (!lines.length && !reason) return null;
  return (
    <Stack gap="sm">
      {lines.map((line, index) => <Text key={index} mono tiny tone="danger">{line}</Text>)}
      {earlier && <Text small>{t("range.last_failure")}</Text>}
      {reason && <Text mono tiny tone="danger">{reason}</Text>}
    </Stack>
  );
}

function somethingToSay(slot: SlotLine, standing: SlotStanding | undefined): boolean {
  return slotStateOf(slot) !== "empty" || Boolean(standing?.blocked.length || standing?.failures.length);
}

function SlotsCard({ slots, pool, onReturned }: {
  slots: SlotLine[];
  pool: Map<number, SlotStanding>;
  onReturned: () => void;
}) {
  const close = useRowAction<number, "post", "/api/allocations/{allocation_id}/close/">("post", "/api/allocations/{allocation_id}/close/");
  const giveBack = async (allocation: number) => {
    await close.run(allocation, { params: { allocation_id: allocation } });
    onReturned();
  };
  const held: Column<SlotLine>[] = [
    { key: "opened_by", label: t("users.col.account"), cell: (slot) => slot.opened_by && <IdentityCell name={slot.opened_by} /> },
    { key: "expires_at", label: t("range.col.expires"), kind: "mono", cell: (slot) => clock(slot.expires_at) },
    {
      key: "close", label: "", kind: "end", width: CLOSE_COLUMN_WIDTH,
      cell: ({ allocation }) => allocation !== null && (
        <RowActions error={close.errorFor(allocation) && errorText(close.errorFor(allocation))}>
          <ConfirmButton key={allocation} small busy={close.busyFor(allocation)} confirm={t("lobby.close_confirm")} onConfirm={() => void giveBack(allocation)}>
            {t("lobby.close")}
          </ConfirmButton>
        </RowActions>
      ),
    },
  ];
  const columns: Column<SlotLine>[] = [
    { key: "wargame", label: t("col.wargame"), kind: "nowrap", cell: (slot) => <WargameName slot={slot} /> },
    {
      key: "state", label: t("col.state"),
      cell: (slot) => {
        const state = slotStateOf(slot);
        return (
          <Stack gap="sm">
            {state !== "empty" && <Row>{state === "running" || state === "deleting"
              ? <Badge tone="warn">{tFor("range.slot_state", state)}</Badge>
              : <Text tone={SLOT_TONE[state]}>{tFor("range.slot_state", state)}</Text>}</Row>}
            {state !== "running" && state !== "deleting" && <ServersNotRunning standing={pool.get(slot.slot)} />}
            <SlotProblems standing={pool.get(slot.slot)} slot={slot} />
          </Stack>
        );
      },
    },
    ...(slots.some((slot) => slot.allocation !== null) ? held : []),
  ];
  const shown = slots.filter((slot) => somethingToSay(slot, pool.get(slot.slot)));
  if (!shown.length) return null;
  return (
    <Card>
      <Table variant="grid" columns={columns} rows={shown} rowKey={(slot) => slot.slot} />
    </Card>
  );
}

interface Operation {
  id: "fill" | "empty" | "leftovers" | "fabric_build" | "fabric_remove";
  tone: "primary" | "danger" | "ghost";
  confirm?: boolean;
  send: () => Promise<unknown>;
}

function doneText(done: Operation["id"], built: Fabric | undefined, refilling: number): string {
  if (done === "fill") return refilling ? t("range.op_done.fill", { count: refilling }) : t("range.op_done.fill_none");
  return tFor("range.op_done", done === "fabric_build" && built?.clean ? "fabric_present" : done);
}

function OperationsCard({ onRange, onPool }: { onRange: (slots: SlotLine[]) => void; onPool: () => void }) {
  const [busy, setBusy] = useState<Operation["id"] | undefined>(undefined);
  const [failed, setFailed] = useState<ApiError | undefined>(undefined);
  const [done, setDone] = useState<Operation["id"] | undefined>(undefined);
  const standing = useResource("/api/staff/range/fabric/", {});
  const [built, setFabric] = useState<Fabric | undefined>(undefined);
  const [refilling, setRefilling] = useState(0);
  const dirty = standing.data?.clean === false;
  const created = built?.created ?? [];
  const groups: Array<{ title: "range.whole" | "range.fabric"; operations: Operation[] }> = [
    {
      title: "range.whole",
      operations: [
        {
          id: "fill", tone: "primary", send: async () => {
            const { slots } = await api.post("/api/staff/range/pool/");
            setRefilling(slots.filter((slot) => slot.refill.state === "running").length);
            onRange(slots);
          },
        },
        { id: "empty", tone: "danger", confirm: true, send: () => api.delete("/api/staff/range/pool/") },
        { id: "leftovers", tone: "ghost", confirm: true, send: () => api.delete("/api/staff/range/leftovers/") },
      ],
    },
    {
      title: "range.fabric",
      operations: [
        { id: "fabric_build", tone: "ghost", send: async () => { setFabric(await api.post("/api/staff/range/fabric/")); standing.reload(); } },
        { id: "fabric_remove", tone: "danger", confirm: true, send: async () => { await api.delete("/api/staff/range/fabric/"); setFabric(undefined); standing.reload(); } },
      ],
    },
  ];
  const run = async (operation: Operation) => {
    if (operation.confirm && !window.confirm(tFor("range.confirm", operation.id))) return;
    setBusy(operation.id);
    setFailed(undefined);
    setDone(undefined);
    try {
      await operation.send();
      setDone(operation.id);
      onPool();
    } catch (error) {
      setFailed(error instanceof ApiError ? error : new ApiError(0, [{ path: "", code: "network" }]));
    } finally {
      setBusy(undefined);
    }
  };
  return (
    <Card>
      {groups.map((group) => (
        <OpRow key={group.title} title={t(group.title)} actions={group.operations.map((operation) => (
          <Button key={operation.id} small tone={operation.tone} busy={busy === operation.id} disabled={busy !== undefined && busy !== operation.id}
            onClick={() => void run(operation)}>
            {tFor("range.op", operation.id)}
          </Button>
        ))} />
      ))}
      {(dirty || created.length > 0) && (
        <OpRow>
          {dirty && <Text tone="warn">{t("range.fabric_dirty")}</Text>}
          {created.length > 0 && <Text small>{t("range.fabric_created", { names: created.join(", ") })}</Text>}
        </OpRow>
      )}
      {(failed || done) && (
        <OpRow>
          {failed ? <Text small tone="danger">{errorText(failed)}</Text> : done && <Text small tone="ok">{doneText(done, built, refilling)}</Text>}
        </OpRow>
      )}
    </Card>
  );
}

function useReadOnChange(slots: SlotLine[] | undefined, readRange: () => void, readPool: () => void): void {
  const states = (slots ?? []).map((slot) => `${slot.slot}:${slotStateOf(slot)}`).join(",");
  useEffect(() => watchRange(readRange), [readRange]);
  const seen = useRef(states);
  useEffect(() => {
    if (seen.current === states) return;
    seen.current = states;
    readPool();
  }, [states, readPool]);
  const deadlines = (slots ?? []).map((slot) => Date.parse(slot.expires_at ?? "")).filter((at) => at > serverNow());
  const next = deadlines.length ? Math.min(...deadlines) : null;
  useEffect(() => {
    if (next === null) return undefined;
    const passed = setTimeout(readRange, next - serverNow() + PAST_DEADLINE_MS);
    return () => clearTimeout(passed);
  }, [next, readRange]);
}

export function Range(_props: PageProps) {
  const range = useResource("/api/staff/range/", {});
  const pool = useResource("/api/staff/range/pool/", {});
  useReadOnChange(range.data?.slots, range.reload, pool.reload);
  const wargames = useResource("/api/staff/wargames/", {});
  rememberWargames(wargames.data);
  const { reload: readNames } = wargames;
  const known = wargames.data?.map((one) => one.id);
  const unnamed = known ? [...new Set((range.data?.slots ?? []).map((slot) => slot.wargame.split(".")[0]!))].filter((id) => id && !known.includes(id)).sort().join() : "";
  useEffect(() => {
    if (unnamed) readNames();
  }, [unnamed, readNames]);
  const bySlot = new Map((pool.data?.slots ?? []).map((standing) => [standing.slot, standing]));
  return (
    <StaffPage section="nav.staff.range">
      <Stack>
        {range.error ? <ErrorNotice error={range.error} /> : !range.data ? <Loading>{t("common.loading")}</Loading> : (
          <SlotsCard slots={range.data.slots} pool={bySlot} onReturned={range.reload} />
        )}
        {pool.error && <ErrorNotice error={pool.error} />}
        <OperationsCard onRange={(slots) => range.setData({ slots })} onPool={() => { range.reload(); pool.reload(); }} />
      </Stack>
    </StaffPage>
  );
}
