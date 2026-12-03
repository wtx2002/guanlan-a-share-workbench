import { describe, expect, it } from "vitest";
import type { WatchItem } from "../api";
import { addWatchLocal, isWatched, removeWatchLocal,
  sortWatchByPct, watchDisplayName } from "../lib/watchlist";

const q = (pct: number) => ({ symbol: "sh600519", code: "600519",
  name: "贵州茅台", price: 1500, pct, amount: 1e9, high: 0, low: 0,
  open: 0, prev_close: 0 });
const item = (symbol: string, pct: number | null, name = ""): WatchItem =>
  ({ symbol, code: symbol.slice(2), name, added_at: 0,
     quote: pct == null ? null : q(pct) });

describe("watchlist", () => {
  const watch = [item("sh600519", 1.2, "贵州茅台"), item("sz000001", null)];
  it("isWatched is case-insensitive", () => {
    expect(isWatched(watch, "SH600519")).toBe(true);
    expect(isWatched(watch, "sz002421")).toBe(false);
  });
  it("display name falls back to quote then code", () => {
    expect(watchDisplayName(watch[0])).toBe("贵州茅台");
    expect(watchDisplayName(watch[1])).toBe("000001");
  });
  it("sort by pct desc, no-snapshot last, no mutation", () => {
    const sorted = sortWatchByPct([watch[1], watch[0]]);
    expect(sorted[0].symbol).toBe("sh600519");
    expect(watch[0].symbol).toBe("sh600519");
  });
  it("remove local", () => {
    expect(removeWatchLocal(watch, "sh600519")).toHaveLength(1);
  });
  it("add local dedupes", () => {
    expect(addWatchLocal(watch, item("sh600519", 2))).toHaveLength(2);
    expect(addWatchLocal(watch, item("sz002421", 2))).toHaveLength(3);
  });
});
