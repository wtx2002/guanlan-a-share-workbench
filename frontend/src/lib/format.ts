/** Pure formatting helpers (unit-tested, no DOM). */
export function pct(v: number): string {
  return `${v >= 0 ? "+" : ""}${v.toFixed(2)}%`;
}
export function cls(v: number): string {
  return v > 0 ? "up" : v < 0 ? "down" : "";
}
export function yi(v: number): string {
  return `${(v / 1e8).toFixed(1)}亿`;
}
export function heatColor(v: number): string {
  const a = Math.min(Math.abs(v) / 5, 1) * 0.75 + 0.12;
  return v >= 0 ? `rgba(240,82,93,${a})` : `rgba(22,185,139,${a})`;
}
export function price(v: number | null | undefined): string {
  return v == null || !Number.isFinite(v) ? "-" : v.toFixed(2);
}
