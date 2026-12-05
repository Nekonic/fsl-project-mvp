import { useState } from "preact/hooks";
import { useEvents } from "../api/hooks";
import { t } from "../strings";
import { Banner } from "../ui";

const BELOW_FLOOR = "limit.below_floor";
const SHARED_KEY = "limit.shared_key";

export function LimitWarningBanner({ round }: { round: number }) {
  const [warned, setWarned] = useState<{ kind: string; zone: string; rate: number; floor: number } | null>(null);
  useEvents(round, [BELOW_FLOOR, SHARED_KEY], (events) => {
    const last = events[events.length - 1];
    if (!last?.body) return;
    const body = last.body;
    setWarned({ kind: last.kind, zone: String(body.zone ?? ""), rate: Number(body.rate_rpm ?? 0), floor: Number(body.floor_rpm ?? 0) });
  }, true);
  if (!warned) return null;
  if (warned.kind === SHARED_KEY) return <Banner title={t("waf.limit.shared_key")} detail={t("waf.limit.shared_key.detail", warned)} />;
  return <Banner title={t("waf.limit.below_floor")} detail={t("waf.limit.below_floor.detail", warned)} />;
}
