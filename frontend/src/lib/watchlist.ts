import type { WatchItem } from "../api";

/** Pure watchlist helpers (unit-tested; server stays source of truth). */
export const isWatched = (watch: WatchItem[], symbol: string) =>
  watch.some((w) => w.symbol === symbol.toLowerCase());

export const watchDisplayName = (w: WatchItem) =>
  w.name || w.quote?.name || w.code;

export function sortWatchByPct(watch: WatchItem[]): WatchItem[] {
  return [...watch].sort(
    (a, b) => (b.quote?.pct ?? -Infinity) - (a.quote?.pct ?? -Infinity));
}

export const removeWatchLocal = (watch: WatchItem[], symbol: string) =>
  watch.filter((w) => w.symbol !== symbol.toLowerCase());

export function addWatchLocal(watch: WatchItem[], item: WatchItem) {
  return isWatched(watch, item.symbol) ? watch : [...watch, item];
}
