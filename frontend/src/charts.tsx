import { useEffect, useRef } from "react";
import * as echarts from "echarts/core";
import { BarChart, CandlestickChart, LineChart } from "echarts/charts";
import {
  DataZoomComponent, GridComponent, LegendComponent, TitleComponent,
  TooltipComponent,
} from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";

echarts.use([BarChart, CandlestickChart, LineChart, DataZoomComponent,
  GridComponent, LegendComponent, TitleComponent, TooltipComponent,
  CanvasRenderer]);
import type { Board } from "./api";

// ECharts wrappers (4 chart kinds): breadth minute line, sector bar,
// daily candlestick, backtest equity curve. Red up / green down (A-share).

function useChart(option: echarts.EChartsCoreOption | null, deps: unknown[]) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!ref.current || !option) return;
    const chart = echarts.init(ref.current);
    chart.setOption(option);
    const onResize = () => chart.resize();
    window.addEventListener("resize", onResize);
    return () => {
      window.removeEventListener("resize", onResize);
      chart.dispose();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  return ref;
}

const base = {
  textStyle: { color: "#c9d1d9" },
  grid: { left: 48, right: 16, top: 32, bottom: 28 },
  tooltip: { trigger: "axis" as const },
};

export interface MinutePoint {
  minute: string; up: number; down: number; flat: number;
  total_amount: number; median_pct: number; stock_count: number;
}

export function BreadthChart({ items }: { items: MinutePoint[] }) {
  const ref = useChart(items.length ? {
    ...base,
    title: { text: "涨跌家数（分钟聚合）", textStyle: { color: "#c9d1d9", fontSize: 13 } },
    legend: { textStyle: { color: "#c9d1d9" }, top: 0, right: 0 },
    xAxis: { type: "category", data: items.map((i) => i.minute.slice(11)) },
    yAxis: { type: "value" },
    series: [
      { name: "上涨", type: "line", smooth: true, data: items.map((i) => i.up),
        itemStyle: { color: "#f0525d" } },
      { name: "下跌", type: "line", smooth: true, data: items.map((i) => i.down),
        itemStyle: { color: "#16b98b" } },
    ],
  } : null, [JSON.stringify(items)]);
  if (!items.length) return <div className="muted">暂无分钟聚合数据（交易时段采集后生成）</div>;
  return <div ref={ref} style={{ width: "100%", height: 220 }} />;
}

export function SectorBarChart({ items, title }: { items: Board[]; title: string }) {
  const top = [...items].sort((a, b) => b.pct - a.pct).slice(0, 15).reverse();
  const ref = useChart(top.length ? {
    ...base,
    title: { text: title, textStyle: { color: "#c9d1d9", fontSize: 13 } },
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
               formatter: (p: { value?: unknown }) => `${Number(p.value).toFixed(2)}%` },
    }],
  } : null, [JSON.stringify(top)]);
  if (!top.length) return <div className="muted">暂无板块数据</div>;
  return <div ref={ref} style={{ width: "100%", height: 340 }} />;
}

export interface KBar {
  date: string; open: number; close: number; high: number; low: number;
  volume: number;
}

export function KlineChart({ bars, name }: { bars: KBar[]; name: string }) {
  const ref = useChart(bars.length ? {
    ...base,
    title: { text: `${name} 日K（前复权）`, textStyle: { color: "#c9d1d9", fontSize: 13 } },
    xAxis: { type: "category", data: bars.map((b) => b.date) },
    yAxis: { type: "value", scale: true },
    dataZoom: [{ type: "inside" }, { type: "slider", height: 16, bottom: 0 }],
    series: [{
      type: "candlestick",
      data: bars.map((b) => [b.open, b.close, b.low, b.high]),
      itemStyle: { color: "#f0525d", color0: "#16b98b",
                   borderColor: "#f0525d", borderColor0: "#16b98b" },
    }],
  } : null, [JSON.stringify(bars)]);
  if (!bars.length) return <div className="muted">日K加载中或数据源失败</div>;
  return <div ref={ref} style={{ width: "100%", height: 300 }} />;
}

export function EquityChart({ curve }: {
  curve: { date: string; equity: number }[];
}) {
  const ref = useChart(curve.length ? {
    ...base,
    title: { text: "回测净值曲线", textStyle: { color: "#c9d1d9", fontSize: 13 } },
    xAxis: { type: "category", data: curve.map((p) => p.date) },
    yAxis: { type: "value", scale: true },
    series: [{
      type: "line", smooth: true, showSymbol: false,
      data: curve.map((p) => p.equity),
      itemStyle: { color: "#58a6ff" },
      areaStyle: { opacity: 0.15 },
    }],
  } : null, [JSON.stringify(curve)]);
  if (!curve.length) return null;
  return <div ref={ref} style={{ width: "100%", height: 240 }} />;
}
