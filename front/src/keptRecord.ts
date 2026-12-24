import { useEffect } from "preact/hooks";
import { useResource } from "./api/hooks";
import { to } from "./links";
import { navigate } from "./router";

export function useKeptRecord(round: number, gone: boolean) {
  const kept = useResource("/api/records/", gone ? { query: { round } } : null);
  const record = kept.data?.[0]?.record;
  useEffect(() => {
    if (record !== undefined) navigate(to.record(record), true);
  }, [record]);
  return { none: kept.data?.length === 0, error: kept.error };
}
