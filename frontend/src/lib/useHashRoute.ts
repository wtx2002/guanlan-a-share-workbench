import { useCallback, useEffect, useState } from "react";
import { stockHash, symbolFromHash } from "./stock";

export const TABS = ["dashboard", "boards", "stock", "knowledge",
  "analysis", "picks", "capital", "notes", "lab", "sources",
  "positions", "calibration", "auction", "sentiment", "announcements",
  "limitreview", "reasons", "screener", "events", "valuation"] as const;
export type Tab = (typeof TABS)[number];

export function tabFromHash(hash: string): Tab {
  const name = hash.replace(/^#\/?/, "").split(/[/?]/)[0];
  return (TABS as readonly string[]).includes(name)
    ? (name as Tab) : "dashboard";
}

export { symbolFromHash };

/** Hash routing: deep links (#/boards, #/stock/sh600519), browser
 *  back/forward work, no router dependency, no server rewrites. */
export function useHashRoute(): [Tab, (t: Tab) => void, string,
                                 (symbol: string) => void] {
  const [tab, setTabState] = useState<Tab>(() =>
    typeof window === "undefined"
      ? "dashboard" : tabFromHash(window.location.hash));
  const [stockSymbol, setStockSymbol] = useState<string>(() =>
    typeof window === "undefined"
      ? "" : symbolFromHash(window.location.hash));
  useEffect(() => {
    const onChange = () => {
      setTabState(tabFromHash(window.location.hash));
      setStockSymbol(symbolFromHash(window.location.hash));
    };
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);
  const navigate = useCallback((t: Tab) => {
    if (typeof window !== "undefined"
        && tabFromHash(window.location.hash) !== t) {
      window.location.hash = `#/${t}`;
    } else {
      setTabState(t);
    }
  }, []);
  const openStockRoute = useCallback((symbol: string) => {
    const hash = stockHash(symbol);
    if (typeof window !== "undefined"
        && window.location.hash !== hash) {
      window.location.hash = hash;
    } else {
      setTabState("stock");
      setStockSymbol(symbolFromHash(hash));
    }
  }, []);
  return [tab, navigate, stockSymbol, openStockRoute];
}
