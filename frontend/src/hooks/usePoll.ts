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
 *  error text. 同一订阅只留一个在途请求：慢请求未完成时不叠发，
 *  完成或失败后再排下一轮，旧响应不会晚于新响应写入。
 *  Re-runs immediately when re-enabled or when the document
 *  becomes visible again (且当前无在途请求).
 *  SSE fallback on read-only workers. */
export function usePoll<T>(fn: () => Promise<T>, ms: number,
                           deps: unknown[] = [], enabled = true) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const fnRef = useRef(fn);
  fnRef.current = fn;
  useEffect(() => {
    if (!enabled) return;
    let alive = true;
    let inFlight = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const schedule = () => {
      if (!alive) return;
      const visible = typeof document === "undefined"
        || document.visibilityState !== "hidden";
      const wait = effectiveInterval(ms, true, visible);
      if (wait != null) timer = setTimeout(load, wait);
    };
    const load = () => {
      if (!alive || inFlight) return;
      inFlight = true;
      fnRef.current()
        .then((d) => { if (alive) { setData(d); setError(""); } })
        .catch((e) => { if (alive) setError(String(e)); })
        .finally(() => {
          inFlight = false;
          schedule();
        });
    };
    const onVisibility = () => {
      if (document.visibilityState === "visible" && !inFlight) {
        if (timer) clearTimeout(timer);
        load();
      }
    };
    load();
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
