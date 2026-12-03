import { useEffect, useState } from "react";

/** Poll fn every ms; keeps last good data, surfaces error text.
 *  This is also the SSE fallback on read-only workers. */
export function usePoll<T>(fn: () => Promise<T>, ms: number,
                           deps: unknown[] = []) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let alive = true;
    const load = () =>
      fn().then((d) => alive && (setData(d), setError("")))
        .catch((e) => alive && setError(String(e)));
    load();
    const id = setInterval(load, ms);
    return () => { alive = false; clearInterval(id); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ms, ...deps]);
  return { data, error };
}
