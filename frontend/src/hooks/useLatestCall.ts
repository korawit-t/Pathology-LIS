import { useCallback, useRef } from "react";

/**
 * Tells the answer a screen is waiting for from a late one. Each `start()`
 * makes every earlier call stale and returns a check for the new one.
 *
 * For anything loaded by clicking a case: open A, then B, and A's answer may
 * arrive last. Applied, it shows A's patient on B's page.
 */
export function useLatestCall() {
  const latest = useRef(0);
  return useCallback(() => {
    const call = ++latest.current;
    return () => latest.current === call;
  }, []);
}
