import { useEffect, useRef, useState } from "react";

/** Effective poll interval: disabled tab -> no polling at all;
 *  hidden document -> 6x slower (background tabs must not hammer
 *  the local backend, but data is not fully frozen either). */
export function effectiveInterval(ms: number, enabled: boolean,
                                  visible: boolean): number | null {
  if (!enabled) return null;
  return visible ? ms : ms * 6;
}

/** Poll fn every ms while enabled; keeps last good data, surfaces
 *  error text. Re-runs immediately when re-enabled or when the
 *  document becomes visible again. SSE fallback on read-only workers. */
export function usePoll<T>(fn: () => Promise<T>, ms: number,
                           deps: unknown[] = [], enabled = true) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const fnRef = useRef(fn);
  fnRef.current = fn;
  useEffect(() => {
    if (!enabled) return;
    let alive = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const load = () =>
      fnRef.current()
        .then((d) => alive && (setData(d), setError("")))
        .catch((e) => alive && setError(String(e)));
    const schedule = () => {
      const visible = typeof document === "undefined"
        || document.visibilityState !== "hidden";
      const wait = effectiveInterval(ms, true, visible);
      if (wait != null) timer = setTimeout(tick, wait);
    };
    const tick = () => { load(); schedule(); };
    const onVisibility = () => {
      if (document.visibilityState === "visible") {
        if (timer) clearTimeout(timer);
        load(); schedule();
      }
    };
    load(); schedule();
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      alive = false;
      if (timer) clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisibility);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ms, enabled, ...deps]);
  return { data, error };
}
