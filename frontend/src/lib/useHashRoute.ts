import { useCallback, useEffect, useState } from "react";

export const TABS = ["dashboard", "boards", "stock", "knowledge",
  "analysis", "picks", "capital", "notes", "lab", "sources"] as const;
export type Tab = (typeof TABS)[number];

export function tabFromHash(hash: string): Tab {
  const name = hash.replace(/^#\/?/, "").split(/[/?]/)[0];
  return (TABS as readonly string[]).includes(name)
    ? (name as Tab) : "dashboard";
}

/** Hash routing: deep links (#/boards), browser back/forward work,
 * no router dependency and no server rewrites needed. */
export function useHashRoute(): [Tab, (t: Tab) => void] {
  const [tab, setTabState] = useState<Tab>(() =>
    typeof window === "undefined"
      ? "dashboard" : tabFromHash(window.location.hash));
  useEffect(() => {
    const onChange = () => setTabState(tabFromHash(window.location.hash));
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);
  const navigate = useCallback((t: Tab) => {
    if (typeof window !== "undefined"
        && tabFromHash(window.location.hash) !== t) {
      window.location.hash = `#/${t}`;  // hashchange updates state
    } else {
      setTabState(t);
    }
  }, []);
  return [tab, navigate];
}
