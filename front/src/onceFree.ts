import { useEffect, useRef } from "preact/hooks";
import { ApiError } from "./api/client";

export const NOT_FREE_YET = "range_not_free_yet";
const NOT_FREE_TRIES = 60;
const NOT_FREE_AGAIN_S = 5;

function pause(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    const timer = setTimeout(resolve, ms);
    signal.addEventListener("abort", () => { clearTimeout(timer); resolve(); }, { once: true });
  });
}

export async function onceFree<Said>(ask: () => Promise<Said>, signal: AbortSignal, onWait: () => void = () => undefined): Promise<Said> {
  for (let left = NOT_FREE_TRIES; ; left -= 1) {
    try {
      return await ask();
    } catch (failed) {
      if (!(failed instanceof ApiError) || !failed.has(NOT_FREE_YET) || left === 0) throw failed;
      onWait();
      await pause((Number(failed.param("retry_after")) || NOT_FREE_AGAIN_S) * 1000, signal);
      if (signal.aborted) throw failed;
    }
  }
}

export function useLeaving(): AbortSignal {
  const left = useRef(new AbortController());
  useEffect(() => {
    const leaving = left.current;
    return () => leaving.abort();
  }, []);
  return left.current.signal;
}
