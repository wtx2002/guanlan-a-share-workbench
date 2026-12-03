/** Pure chart derivations (unit-tested). Missing inputs stay null —
 *  never interpolated or invented. */
export function movingAverage(values: number[], n: number):
    (number | null)[] {
  const out: (number | null)[] = [];
  let sum = 0;
  values.forEach((v, i) => {
    sum += v;
    if (i >= n) sum -= values[i - n];
    out.push(i + 1 >= n ? sum / n : null);
  });
  return out;
}

/** Drawdown % from running peak (<= 0). */
export function drawdownSeries(values: number[]): number[] {
  let peak = -Infinity;
  return values.map((v) => {
    peak = Math.max(peak, v);
    return peak > 0 ? (v / peak - 1) * 100 : 0;
  });
}

export interface IntradayPoint {
  time: string; price: number;
  volume?: number | null; amount?: number | null;
}

/** Volume-weighted average price line from intraday points.
 *  Cumulative volume series (monotonic) are differenced first;
 *  per-bar volume is used as-is. No usable volume -> all null so
 *  the UI can state the VWAP is missing instead of faking it. */
export function vwapSeries(points: IntradayPoint[]): (number | null)[] {
  const vols = points.map((p) =>
    p.volume != null && Number.isFinite(p.volume) && p.volume > 0
      ? p.volume : null);
  if (!vols.some((v) => v != null)) return points.map(() => null);
  const present = vols.filter((v): v is number => v != null);
  const cumulative = present.length > 1
    && present.every((v, i) => i === 0 || v >= present[i - 1]);
  let pv = 0, vol = 0, prev: number | null = null;
  return points.map((p, i) => {
    const v = vols[i];
    if (v != null) {
      const w = cumulative ? v - (prev ?? 0) : v;
      prev = v;
      if (w > 0) { pv += p.price * w; vol += w; }
    }
    return vol > 0 ? pv / vol : null;
  });
}

/** Human label for the kline endpoint's real price basis. The bars'
 *  OHLC are qfq-adjusted whenever Tencent supplied them; only the
 *  Sina fallback is unadjusted. Never claim 前复权 for Sina bars. */
export function klineBasisLabel(source: string | undefined): string {
  switch (source) {
    case "tencent_raw+qfq": return "前复权（腾讯qfq，含未复权原始价）";
    case "tencent_qfq+sina_raw":
      return "前复权（腾讯qfq，未复权腿来自新浪）";
    case "tencent_qfq_only": return "前复权（腾讯qfq，无未复权腿）";
    case "sina": return "未复权（新浪日K回退）";
    default: return source ? `复权口径见数据源：${source}` : "复权口径未知";
  }
}
