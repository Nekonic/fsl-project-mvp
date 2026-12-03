import { useResource } from "../api/hooks";
import { t, tFor } from "../strings";
import { AsideCard, KeyValue, Stack, Text } from "../ui";

const SPENT_EVENTS = ["origin.refused", "round.ended"];

export function DefenceSpentOrigins({ round }: { round: number }) {
  const traffic = useResource("/api/rounds/{round_id}/defence/traffic/", { params: { round_id: round } }, { refreshOn: { round, kinds: SPENT_EVENTS } });
  const spent = (traffic.data?.by_origin ?? []).filter((origin) => origin.spent_by);
  return (
    <AsideCard>
      <KeyValue items={[[t("origins.spent"), spent.length
        ? <Stack gap="sm">{spent.map((origin) => <Text key={origin.ip} mono>{`${origin.ip} · ${tFor("origins.spent_by", origin.spent_by)}`}</Text>)}</Stack>
        : <Text tone="muted">{t("common.none")}</Text>]]} />
    </AsideCard>
  );
}
