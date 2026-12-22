import { useEffect, useState } from "preact/hooks";
import type { Schemas } from "../../api/client";
import { useAction, useResource } from "../../api/hooks";
import { errorText, t } from "../../strings";
import { Button, Card, CardHead, ErrorNotice, Input, Row, Stack, Table, Text, type Column } from "../../ui";

type Places = Schemas["Places"];
type WargameLine = Schemas["StaffWargameLine"];

export interface ReadyRangesProps {
  version: number;
  onChanged: () => void;
}

export function placesLine(places: Places): string {
  return t("staff.ready.slots", { in_use: places.in_use, slots: places.slots });
}

export function sizeLine(places: Places): string {
  return t("staff.ready.size", { count: places.kept_ready, vcpus: places.vcpus, ram: Math.round(places.ram_mb / 1024) });
}

function CountCell({ line, onSaved }: { line: WargameLine; onSaved: (places: Places) => void }) {
  const [count, setCount] = useState(String(line.ready_ranges));
  const saving = useAction("put", "/api/staff/wargames/{wargame_id}/ready-ranges/");
  useEffect(() => setCount(String(line.ready_ranges)), [line.ready_ranges]);
  const wanted = Number(count);
  const changed = count.trim() !== "" && Number.isInteger(wanted) && wanted >= 0 && wanted !== line.ready_ranges;
  const save = async () => {
    const said = await saving.run({ params: { wargame_id: line.id }, body: { count: wanted } });
    if (said) onSaved(said);
  };
  return (
    <Stack gap="sm">
      <Row>
        <span class="input-count"><Input type="number" min={0} value={count} onValue={setCount} aria-label={line.id} /></span>
        <Button small disabled={!changed} busy={saving.busy} onClick={() => void save()}>{t("staff.ready.apply")}</Button>
      </Row>
      {saving.error && <Text small tone="danger">{errorText(saving.error)}</Text>}
    </Stack>
  );
}

export function ReadyRanges({ version, onChanged }: ReadyRangesProps) {
  const listed = useResource("/api/staff/wargames/", {});
  const read = useResource("/api/staff/range/places/", {});
  const [places, setPlaces] = useState<Places | null>(null);
  const { reload: reloadList } = listed;
  const { reload: reloadPlaces } = read;
  useEffect(() => {
    if (version) {
      reloadList();
      reloadPlaces();
    }
  }, [version, reloadList, reloadPlaces]);
  useEffect(() => {
    if (read.data) setPlaces(read.data);
  }, [read.data]);
  const saved = (said: Places) => {
    setPlaces(said);
    reloadList();
    onChanged();
  };
  const columns: Column<WargameLine>[] = [
    { key: "wargame", label: t("col.wargame"), kind: "nowrap", cell: (line) => <Text strong tone="heading">{`${line.id} ${line.name}`}</Text> },
    { key: "count", label: t("staff.ready.count"), cell: (line) => <CountCell line={line} onSaved={saved} /> },
  ];
  return (
    <Card>
      <CardHead title={t("staff.ready.title")}
        meta={places ? <>{placesLine(places)}{places.kept_ready > 0 && <><br />{sizeLine(places)}</>}</> : undefined} />
      {listed.error && <ErrorNotice error={listed.error} />}
      {read.error && <ErrorNotice error={read.error} />}
      <Table variant="grid" columns={columns} rows={listed.data ?? []} rowKey={(line) => line.id} />
    </Card>
  );
}
