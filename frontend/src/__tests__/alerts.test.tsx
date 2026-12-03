import { describe, expect, it } from "vitest";
import { renderToString } from "react-dom/server";
import type { PriceAlert, Quote } from "../api";
import { PriceAlertsPanel, alertDirectionLabel }
  from "../components/PriceAlertsPanel";

const stock: Quote = { symbol: "sh600519", code: "600519", name: "贵州茅台",
  price: 10, pct: 1, amount: 1e9, high: 10.5, low: 9.5, open: 9.8,
  prev_close: 9.9 };
const alerts: PriceAlert[] = [
  { id: 1, symbol: "sh600519", code: "600519", name: "贵州茅台",
    direction: "down", direction_label: "跌破", price: 9.5,
    note: "支撑位", active: true, current_price: 10, triggered: false,
    triggered_at: "", triggered_price: null, created_at: "2026-12-03" },
  { id: 2, symbol: "sh600519", code: "600519", name: "贵州茅台",
    direction: "up", direction_label: "突破", price: 10.5,
    note: "压力位", active: true, current_price: 10.6, triggered: true,
    triggered_at: "2026-12-03T10:00:00+08:00", triggered_price: 10.6,
    created_at: "2026-12-03" },
];

describe("PriceAlertsPanel (turn32 merge)", () => {
  it("offers support/resistance one-click creation, remind only", () => {
    const html = renderToString(
      <PriceAlertsPanel stock={stock} alerts={alerts}
        onCreate={() => {}} onRemove={() => {}} />);
    expect(html).toContain("只提醒，不自动下单");
    expect(html).toContain("突破日内高点");
    expect(html).toContain("跌破日内低点");
    expect(html).toContain("待触发");
    expect(html).toContain("已触发");
    expect(html).toContain("删除");
  });
  it("empty state and direction labels", () => {
    const html = renderToString(
      <PriceAlertsPanel stock={null} alerts={[]} />);
    expect(html).toContain("暂无价格预警");
    expect(alertDirectionLabel("down")).toBe("跌破");
    expect(alertDirectionLabel("up")).toBe("突破");
  });
});
