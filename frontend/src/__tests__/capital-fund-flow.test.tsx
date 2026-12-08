import { describe, expect, it } from "vitest";
import { renderToString } from "react-dom/server";
import type { CapitalSignals } from "../api";
import { CapitalPage } from "../pages/CapitalPage";

const base: CapitalSignals = {
  trade_date: "2026-12-03", updated_at: "2026-12-03T22:30:00",
  stale: false, institution_net_buy: [], institution_net_sell: [],
  block_trade_discounts: [], northbound: { status: "discontinued", note: "北向每日净买官方已停止披露" },
  volume_signals: { main_entry: [], dip_buy: [], main_exit: [] },
  stock_count: 5566, errors: {}, disclaimer: "仅供研究参考",
};

describe("CapitalPage fund flow (东方财富四档净额)", () => {
  it("renders inflow/outflow tops with source and basis", () => {
    const capital: CapitalSignals = { ...base, fund_flow: {
      source: "东方财富资金流向（手机页面接口，按单笔金额分档）",
      basis: "四档净额为东财按单笔金额分档统计，非真实账户/席位数据",
      updated_at: "2026-12-03T22:30:00", stale: false,
      total: 5566, fetched: 5566, complete: true, missing_pages: [],
      errors: {}, by_code_count: 5566,
      main_inflow_top: [{ code: "002131", name: "利欧股份", price: 4.4,
        pct: 10, main_net_yi: 12.69, main_pct: 48.76,
        super_large_yi: 13.63, large_yi: -0.93,
        medium_yi: -6.03, small_yi: -6.66 }],
      main_outflow_top: [{ code: "600601", name: "方正科技", price: 9.98,
        pct: -2, main_net_yi: -3.5, main_pct: -20,
        super_large_yi: -2, large_yi: -1.5,
        medium_yi: 1, small_yi: 2.5 }],
    } };
    const html = renderToString(
      <CapitalPage capital={capital} error="" onRefresh={() => {}} />);
    expect(html).toContain("主力净流入榜（东方财富四档净额）");
    expect(html).toContain("主力净流出榜（东方财富四档净额）");
    expect(html).toContain("利欧股份");
    expect(html).toContain("12.69");
    expect(html).toContain("5566/5566");
    expect(html).toContain("非真实账户/席位数据");
  });

  it("renders Beijing block trade with its own date and amount", () => {
    const capital: CapitalSignals = { ...base,
      trade_date: "2026-12-04",
      block_trade_date: "2026-12-07",
      block_trade_count: 1,
      block_trade_amount: 5369000,
      block_trade_discounts: [{
        code: "920475", symbol: "bj920475", name: "三友科技",
        deal_price: 9.1, close_price: 9.25, premium_pct: -1.62,
        discount_pct: 1.62, amount: 5369000, amount_yi: 0.05,
        buyer: "买方营业部", seller: "卖方营业部", change_rate: -4.34,
      }],
    };
    const html = renderToString(
      <CapitalPage capital={capital} error="" onRefresh={() => {}} />);
    expect(html).toContain("大宗实际数据日期");
    expect(html).toContain("2026-12-07");
    expect(html).toContain("1笔");
    expect(html).toContain("536.9万元");
    expect(html).toContain("三友科技");
    expect(html).toContain("#/stock/bj920475");
  });

  it("labels actual dates, cache, sources and missing parts", () => {
    const capital: CapitalSignals = { ...base,
      today: "2026-12-06", is_trading_day_today: false,
      trade_date: "2026-12-04", block_trade_date: "",
      cached: true, complete: false, missing_parts: ["大宗交易"],
      data_notes: ["龙虎榜实际数据日期是2026-12-04，不是今天（2026-12-06）",
        "结果不完整，没取到或没取全的部分：大宗交易。缺的部分没有编数。"],
      sources: { billboard: "东方财富龙虎榜机构席位（盘后披露）",
        block_trade: "东方财富大宗交易（盘后披露）",
        volume_signals: "全市场行情快照推断（不是真实账户数据）" },
      institution_net_buy_total: 20,
      errors: { block_trade: "down" },
    };
    const html = renderToString(
      <CapitalPage capital={capital} error="" onRefresh={() => {}} />)
      .replace(/<!-- -->/g, "");
    expect(html).toContain("非交易日");
    expect(html).toContain("龙虎榜实际数据日期 2026-12-04");
    expect(html).toContain("大宗实际数据日期 无数据（空缺）");
    expect(html).toContain("这次显示的是缓存，没有重新去抓");
    expect(html).toContain("东方财富龙虎榜机构席位");
    expect(html).toContain("大宗交易没取到数据（空缺）");
    expect(html).toContain("大宗没取到数据（空缺），不是没有大宗交易");
    expect(html).not.toContain("block_trade 数据源失败");
  });

  it("without fund_flow section renders empty tops, no crash", () => {
    const html = renderToString(
      <CapitalPage capital={base} error="" onRefresh={() => {}} />);
    expect(html).toContain("主力净流入榜");
    expect(html).toContain("暂无数据");
  });
});
