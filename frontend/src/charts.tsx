import { useEffect, useRef } from "react";
import * as echarts from "echarts/core";
import { BarChart, CandlestickChart, LineChart } from "echarts/charts";
import {
  AxisPointerComponent, DataZoomComponent, GridComponent,
  LegendComponent, MarkPointComponent, TitleComponent,
  TooltipComponent,
} from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
import type { Board } from "./api";
import { drawdownSeries, klineBasisLabel, movingAverage,
  vwapSeries, type IntradayPoint } from "./lib/chartMath";

echarts.use([BarChart, CandlestickChart, LineChart,
  AxisPointerComponent, DataZoomComponent, GridComponent,
  LegendComponent, MarkPointComponent, TitleComponent,
  TooltipComponent, CanvasRenderer]);

// ECharts wrappers. One instance per mount, reused across data
// refreshes (setOption only) so user dataZoom survives; ResizeObserver
// instead of window resize. Red up / green down (A-share).

function useChart(option: echarts.EChartsCoreOption | null) {
  const ref = useRef<HTMLDivElement>(null);
  const chartRef = useRef<echarts.ECharts | null>(null);
  useEffect(() => {
    if (!ref.current) return;
    const chart = echarts.init(ref.current);
    chartRef.current = chart;
    const ro = typeof ResizeObserver !== "undefined"
      ? new ResizeObserver(() => chart.resize()) : null;
    ro?.observe(ref.current);
    return () => {
      ro?.disconnect();
      chart.dispose();
      chartRef.current = null;
    };
  }, []);
  useEffect(() => {
    // notMerge=false keeps dataZoom state across refreshes.
    if (chartRef.current && option)
      chartRef.current.setOption(option, { notMerge: false });
  }, [option]);
  return ref;
}

const base = {
  textStyle: { color: "#c9d1d9" },
  grid: { left: 48, right: 16, top: 32, bottom: 28 },
  tooltip: { trigger: "axis" as const,
    axisPointer: { type: "cross" as const } },
  axisPointer: { link: [{ xAxisIndex: "all" as const }] },
};
const title = (text: string) => ({
  text, textStyle: { color: "#c9d1d9", fontSize: 13 } });
const legend = { textStyle: { color: "#c9d1d9" }, top: 0, right: 0 };

export interface MinutePoint {
  minute: string; up: number; down: number; flat: number;
  total_amount: number; median_pct: number; stock_count: number;
}

export function BreadthChart({ items }: { items: MinutePoint[] }) {
  const ref = useChart(items.length ? {
    ...base, title: title("涨跌家数（分钟聚合）"), legend,
    xAxis: { type: "category", data: items.map((i) => i.minute.slice(11)) },
    yAxis: { type: "value" },
    series: [
      { name: "上涨", type: "line", smooth: true, showSymbol: false,
        data: items.map((i) => i.up), itemStyle: { color: "#f0525d" } },
      { name: "下跌", type: "line", smooth: true, showSymbol: false,
        data: items.map((i) => i.down), itemStyle: { color: "#16b98b" } },
    ],
  } : null);
  if (!items.length)
    return <div className="muted">暂无分钟聚合数据（交易时段采集后生成）</div>;
  return <div ref={ref} className="chart chart-220" />;
}

export function SectorBarChart({ items, title: t }:
    { items: Board[]; title: string }) {
  const top = [...items].sort((a, b) => b.pct - a.pct).slice(0, 15).reverse();
  const ref = useChart(top.length ? {
    ...base, title: title(t),
    grid: { left: 90, right: 40, top: 32, bottom: 24 },
    xAxis: { type: "value", axisLabel: { formatter: "{value}%" } },
    yAxis: { type: "category", data: top.map((b) => b.name) },
    series: [{
      type: "bar",
      data: top.map((b) => ({
        value: b.pct,
        itemStyle: { color: b.pct >= 0 ? "#f0525d" : "#16b98b" },
      })),
      label: { show: true, position: "right", color: "#c9d1d9",
               formatter: (p: { value?: unknown }) =>
                 `${Number(p.value).toFixed(2)}%` },
    }],
  } : null);
  if (!top.length) return <div className="muted">暂无板块数据</div>;
  return <div ref={ref} className="chart chart-340" />;
}

export interface KBar {
  date: string; open: number; close: number; high: number; low: number;
  volume: number;
}

const MA_DEFS: [number, string][] = [[5, "#f2c94c"], [10, "#4f8ff7"],
  [20, "#9b7ff2"], [60, "#2ea88a"]];

/** Daily K + MA5/10/20/60 + volume sub-chart, crosshair-linked.
 *  `source` is the kline endpoint's real basis (qfq vs unadjusted
 *  Sina fallback) — the title states it, never assumes 前复权. */
export function KlineChart({ bars, name, source }:
    { bars: KBar[]; name: string; source?: string }) {
  const closes = bars.map((b) => b.close);
  const ref = useChart(bars.length ? {
    ...base,
    title: title(`${name} 日K（${klineBasisLabel(source)}）`),
    legend,
    grid: [{ left: 56, right: 16, top: 36, height: "52%" },
           { left: 56, right: 16, top: "70%", height: "14%" }],
    xAxis: [
      { type: "category", data: bars.map((b) => b.date),
        axisLabel: { show: false } },
      { type: "category", gridIndex: 1, data: bars.map((b) => b.date) },
    ],
    yAxis: [{ type: "value", scale: true },
            { type: "value", gridIndex: 1,
              axisLabel: { formatter: (v: number) =>
                v >= 1e8 ? `${(v / 1e8).toFixed(1)}亿`
                  : v >= 1e4 ? `${(v / 1e4).toFixed(0)}万` : `${v}` } }],
    dataZoom: [{ type: "inside", xAxisIndex: [0, 1] },
               { type: "slider", xAxisIndex: [0, 1], height: 16,
                 bottom: 0 }],
    series: [
      { name: "日K", type: "candlestick",
        data: bars.map((b) => [b.open, b.close, b.low, b.high]),
        itemStyle: { color: "#f0525d", color0: "#16b98b",
                     borderColor: "#f0525d", borderColor0: "#16b98b" } },
      ...MA_DEFS.map(([n, color]) => ({
        name: `MA${n}`, type: "line" as const, showSymbol: false,
        smooth: true, connectNulls: false,
        data: movingAverage(closes, n),
        lineStyle: { width: 1, color }, itemStyle: { color },
      })),
      { name: "成交量", type: "bar", xAxisIndex: 1, yAxisIndex: 1,
        data: bars.map((b) => ({
          value: b.volume,
          itemStyle: { color: b.close >= b.open ? "#f0525d" : "#16b98b" },
        })) },
    ],
  } : null);
  if (!bars.length) return <div className="muted">日K加载中或数据源失败</div>;
  return <div ref={ref} className="chart chart-340" />;
}

/** Intraday price + VWAP. Points come from the analysis card's
 *  trend.intraday (THS 1-min / Sina 15-min / stored snapshots);
 *  without volume the VWAP is stated missing, not drawn. */
export function IntradayChart({ points, name, sourceLabel }:
    { points: IntradayPoint[]; name: string; sourceLabel?: string }) {
  const vwap = vwapSeries(points);
  const hasVwap = vwap.some((v) => v != null);
  const ref = useChart(points.length ? {
    ...base,
    title: title(`${name} 分时${sourceLabel ? `（${sourceLabel}）` : ""}`),
    legend,
    xAxis: { type: "category",
      data: points.map((p) => p.time.slice(11, 16)) },
    yAxis: { type: "value", scale: true },
    dataZoom: [{ type: "inside" }],
    series: [
      { name: "分时价", type: "line", showSymbol: false,
        data: points.map((p) => p.price),
        itemStyle: { color: "#4f8ff7" },
        areaStyle: { opacity: 0.12 } },
      ...(hasVwap ? [{ name: "均价VWAP（量加权推算）", type: "line" as const,
        showSymbol: false, data: vwap,
        lineStyle: { width: 1, color: "#f2c94c" },
        itemStyle: { color: "#f2c94c" } }] : []),
    ],
  } : null);
  if (!points.length)
    return <div className="muted">
      分时数据缺失（后端未返回分时点，未编造）</div>;
  return (<>
    <div ref={ref} className="chart chart-300" />
    {!hasVwap && <div className="muted">
      分时点无成交量字段，均价线（VWAP）缺失，未编造</div>}
  </>);
}

export interface TradeMark { date: string; price: number;
  exit_date: string; exit_price: number; return_pct: number }

/** Backtest equity + optional benchmark (index kline fetched by the
 *  caller; absent = stated missing) + drawdown sub-chart + buy/sell
 *  marks from trade_list. */
export function EquityChart({ curve, trades = [], benchmark }:
    { curve: { date: string; equity: number }[];
      trades?: TradeMark[];
      benchmark?: { date: string; equity: number }[] | null }) {
  const dates = curve.map((p) => p.date);
  const benchByDate = new Map((benchmark ?? []).map((p) => [p.date, p.equity]));
  const benchData = dates.map((d) => benchByDate.get(d) ?? null);
  const hasBench = benchData.some((v) => v != null);
  const marks = trades.flatMap((t) => [
    { name: "买入", coord: [t.date, curve.find((p) => p.date === t.date)
        ?.equity ?? null], value: `买 ${t.price}`,
      itemStyle: { color: "#f0525d" } },
    { name: "卖出", coord: [t.exit_date,
        curve.find((p) => p.date === t.exit_date)?.equity ?? null],
      value: `卖 ${t.exit_price}`,
      itemStyle: { color: "#16b98b" } },
  ]).filter((m) => m.coord[1] != null);
  const ref = useChart(curve.length ? {
    ...base, title: title("回测净值曲线"), legend,
    grid: [{ left: 64, right: 16, top: 36, height: "50%" },
           { left: 64, right: 16, top: "68%", height: "16%" }],
    xAxis: [{ type: "category", data: dates, axisLabel: { show: false } },
            { type: "category", gridIndex: 1, data: dates }],
    yAxis: [{ type: "value", scale: true },
            { type: "value", gridIndex: 1,
              axisLabel: { formatter: "{value}%" } }],
    dataZoom: [{ type: "inside", xAxisIndex: [0, 1] },
               { type: "slider", xAxisIndex: [0, 1], height: 16,
                 bottom: 0 }],
    series: [
      { name: "策略净值", type: "line", smooth: true, showSymbol: false,
        data: curve.map((p) => p.equity),
        itemStyle: { color: "#58a6ff" }, areaStyle: { opacity: 0.15 },
        markPoint: marks.length ? { symbolSize: 42,
          label: { fontSize: 10, color: "#fff" }, data: marks } : undefined },
      ...(hasBench ? [{ name: "基准（上证指数归一）", type: "line" as const,
        smooth: true, showSymbol: false, connectNulls: true,
        data: benchData, lineStyle: { width: 1, color: "#9ba8bd" },
        itemStyle: { color: "#9ba8bd" } }] : []),
      { name: "回撤%", type: "line", xAxisIndex: 1, yAxisIndex: 1,
        showSymbol: false,
        data: drawdownSeries(curve.map((p) => p.equity)),
        itemStyle: { color: "#16b98b" },
        areaStyle: { opacity: 0.2 } },
    ],
  } : null);
  if (!curve.length) return null;
  return (<>
    <div ref={ref} className="chart chart-340" />
    {!hasBench && <div className="muted">
      基准曲线缺失（回测接口无基准字段，指数日K亦未取到，未编造）</div>}
  </>);
}
