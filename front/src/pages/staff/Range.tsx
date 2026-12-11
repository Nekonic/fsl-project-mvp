import { useEffect, useRef, useState } from "preact/hooks";
import { api, ApiError, type Schemas } from "../../api/client";
import { useResource } from "../../api/hooks";
import { to } from "../../links";
import type { PageProps } from "../../routes";
import { AppPage } from "../../shell/AppPage";
import { rememberWargames, wargameName } from "../../wargame";
import { errorText, t, tFor } from "../../strings";
import { Badge, Button, Card, CardHead, ErrorNotice, Loading, PageBody, Row, Stack, Table, Text, type Column, type TextTone, ServerStates, OpRow } from "../../ui";

type SlotLine = Schemas["SlotLine"];
type SlotStanding = Schemas["SlotStanding"];
type Server = Schemas["Server"];
type Fabric = Schemas["Fabric"];

export const SLOT_READ_EVERY_MS = 5_000;
const HOSTS = ["kali", "waf", "infra", "target"];

type SlotState = "allocated" | "idle" | "running" | "failed";

const SLOT_TONE: Record<Exclude<SlotState, "running">, TextTone> = { allocated: "info", idle: "ok", failed: "danger" };
const SERVER_TONE: Partial<Record<Server["state"], TextTone>> = { setting_up: "warn", building: "warn", failed: "danger" };

function slotStateOf(slot: SlotLine): SlotState {
  if (slot.allocation !== null) return "allocated";
  if (slot.refill.state === "running" || slot.refill.state === "failed") return slot.refill.state;
  return "idle";
}

function WargameName({ id }: { id: string }) {
  return <Text strong tone="heading">{wargameName(id)}</Text>;
}

function serverState(server: Server | undefined): string {
  if (!server) return t("server_state.missing");
  return tFor("server_state", server.state);
}

function Servers({ standing, reading }: { standing: SlotStanding | undefined; reading: boolean }) {
  if (!standing && reading) return <Text small>{t("range.servers_reading")}</Text>;
  if (!standing) return null;
  const byHost = new Map(standing.servers.map((server) => [server.host, server]));
  const hosts = [...HOSTS.filter((host) => byHost.has(host)), ...standing.servers.map((server) => server.host).filter((host) => !HOSTS.includes(host))];
  const shown: Array<[string, Server | undefined]> = (hosts.length ? hosts : HOSTS).map((host) => [host, byHost.get(host)]);
  return (
    <ServerStates servers={shown.map(([host, server]) => ({
      host, tone: server ? SERVER_TONE[server.state] : undefined, state: serverState(server),
    }))} />
  );
}

function SlotProblems({ standing, slot }: { standing: SlotStanding | undefined; slot: SlotLine }) {
  const lines = [...(standing?.blocked ?? []), ...(standing?.failures ?? []), ...(slot.refill.state === "failed" && slot.refill.reason ? [slot.refill.reason] : [])];
  if (!lines.length) return null;
  return (
    <Stack gap="sm">
      {lines.map((line, index) => <Text key={index} mono tiny tone="danger">{line}</Text>)}
    </Stack>
  );
}

function SlotsCard({ slots, pool, poolReading }: {
  slots: SlotLine[];
  pool: Map<number, SlotStanding>;
  poolReading: boolean;
}) {
  const columns: Column<SlotLine>[] = [
    { key: "slot", label: t("lobby.slot"), kind: "key", cell: (slot) => t("slot.stack", { slot: slot.slot }) },
    { key: "wargame", label: t("col.wargame"), kind: "nowrap", cell: (slot) => <WargameName id={slot.wargame} /> },
    {
      key: "state", label: t("col.state"),
      cell: (slot) => {
        const state = slotStateOf(slot);
        return (
          <Stack gap="sm">
            <Row>{state === "running"
              ? <Badge tone="warn">{tFor("range.slot_state", state)}</Badge>
              : <Text tone={SLOT_TONE[state]}>{tFor("range.slot_state", state)}</Text>}</Row>
            <SlotProblems standing={pool.get(slot.slot)} slot={slot} />
          </Stack>
        );
      },
    },
    {
      key: "allocation", label: t("range.col.allocation"), kind: "nowrap",
      cell: (slot) => slot.allocation === null
        ? null
        : <Button tone="link" small href={to.allocation(slot.allocation)}>
          {t("allocation.name", { allocation: slot.allocation })}
        </Button>,
    },
    { key: "servers", label: t("range.col.servers"), cell: (slot) => (slotStateOf(slot) === "running" ? null : <Servers standing={pool.get(slot.slot)} reading={poolReading} />) },
  ];
  return (
    <Card>
      <CardHead title={t("range.slots")} />
      <Table variant="grid" columns={columns} rows={slots} rowKey={(slot) => slot.slot} />
    </Card>
  );
}

interface Operation {
  id: "fill" | "empty" | "leftovers" | "fabric_build" | "fabric_remove";
  tone: "primary" | "danger" | "ghost";
  confirm?: boolean;
  send: () => Promise<unknown>;
}

export function doneText(done: Operation["id"], built: Fabric | undefined, refilling: number): string {
  if (done === "fill") return refilling ? t("range.op_done.fill", { count: refilling }) : t("range.op_done.fill_none");
  return tFor("range.op_done", done === "fabric_build" && built?.clean ? "fabric_present" : done);
}

function OperationsCard({ notCloud, onRange, onPool }: { notCloud: ApiError | undefined; onRange: (slots: SlotLine[]) => void; onPool: () => void }) {
  const [busy, setBusy] = useState<Operation["id"] | undefined>(undefined);
  const [failed, setFailed] = useState<ApiError | undefined>(undefined);
  const [done, setDone] = useState<Operation["id"] | undefined>(undefined);
  const standing = useResource("/api/staff/range/fabric/", {});
  const [built, setFabric] = useState<Fabric | undefined>(undefined);
  const [refilling, setRefilling] = useState(0);
  const fabric = standing.data;
  const groups: Array<{ title: "range.pool" | "range.fabric"; operations: Operation[] }> = [
    {
      title: "range.pool",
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
        { id: "fabric_build", tone: "primary", send: async () => { setFabric(await api.post("/api/staff/range/fabric/")); standing.reload(); } },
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
      {fabric && (
        <OpRow>
          {!fabric.clean && <Text tone="warn">{t("range.fabric_dirty")}</Text>}
          <Text small>{t("range.fabric_present", { names: fabric.present.join(" · ") || "" })}</Text>
          {built && built.created.length > 0 && <Text small>{t("range.fabric_created", { names: built.created.join(" · ") })}</Text>}
        </OpRow>
      )}
      {notCloud && !failed && <OpRow><Text small tone="danger">{errorText(notCloud)}</Text></OpRow>}
      {(failed || done) && (
        <OpRow>
          {failed ? <Text small tone="danger">{errorText(failed)}</Text> : done && <Text small tone="ok">{doneText(done, built, refilling)}</Text>}
        </OpRow>
      )}
    </Card>
  );
}

export function slotsChanging(slots: SlotLine[]): boolean {
  return slots.some((slot) => slotStateOf(slot) === "allocated" || slotStateOf(slot) === "running");
}

function useReadWhileChanging(slots: SlotLine[] | undefined, readRange: () => void, readPool: () => void): void {
  const changing = slotsChanging(slots ?? []);
  const states = (slots ?? []).map((slot) => `${slot.slot}:${slotStateOf(slot)}`).join(",");
  useEffect(() => {
    if (!changing) return undefined;
    const timer = setInterval(readRange, SLOT_READ_EVERY_MS);
    return () => clearInterval(timer);
  }, [changing, readRange]);
  const seen = useRef(states);
  useEffect(() => {
    if (seen.current === states) return;
    seen.current = states;
    readPool();
  }, [states, readPool]);
}

export function Range(_props: PageProps) {
  const range = useResource("/api/staff/range/", {});
  const pool = useResource("/api/staff/range/pool/", {});
  useReadWhileChanging(range.data?.slots, range.reload, pool.reload);
  const wargames = useResource("/api/staff/wargames/", {});
  rememberWargames(wargames.data);
  const bySlot = new Map((pool.data?.slots ?? []).map((standing) => [standing.slot, standing]));
  const poolRefused = pool.error && !pool.error.has("range_not_cloud") ? pool.error : undefined;
  return (
    <AppPage title={t("page.staff.range")} crumbs={[{ label: t("page.staff.range") }]}>
      <PageBody>
        <Stack>
            {range.error ? <ErrorNotice error={range.error} /> : !range.data ? <Loading>{t("common.loading")}</Loading> : (
              <SlotsCard slots={range.data.slots} pool={bySlot} poolReading={!pool.data && !pool.error} />
            )}
            {poolRefused && <ErrorNotice error={poolRefused} />}
            <OperationsCard notCloud={pool.error?.has("range_not_cloud") ? pool.error : undefined} onRange={(slots) => range.setData({ slots })} onPool={() => { range.reload(); pool.reload(); }} />
        </Stack>
      </PageBody>
    </AppPage>
  );
}
