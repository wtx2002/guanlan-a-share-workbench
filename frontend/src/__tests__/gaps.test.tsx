import { describe, expect, it } from "vitest";
import { renderToString } from "react-dom/server";
import { EventCalendarView, LimitReviewView, ReasonCardsView,
  ScreenerPage, ValuationView } from "../pages/GapsPages";
import { tabFromHash, TABS } from "../lib/useHashRoute";

describe("competitor gap pages", () => {
  it("limit review shows promotion rate and basis", () => {
    const html = renderToString(<LimitReviewView data={{
      status: "ok", sample_date: "2026-12-04", sample_count: 2,
      matched_count: 2, today_limit_up: 1,
      money_effect: { promotion_rate_pct: 50, red_rate_pct: 50,
        avg_pct: 2.5, median_pct: 2.5, board_trade_win_rate_pct: 50,
        broken_today: 0, limit_down_today: 0 },
      ladder: [{ height: 2, count: 1, stocks: [
        { code: "000001", name: "测试股" }] }],
      cohort: [{ code: "000001", name: "测试股", yesterday_height: 1,
        pct: 10, open_pct: 5, limit_up_today: true,
        board_trade_return_pct: 10 }],
      basis: { board_trade_return: "不代表涨停排队真实成交" },
    }} />);
    expect(html).toContain("涨停复盘");
    expect(html).toContain("晋级率");
    expect(html).toContain("不代表涨停排队真实成交");
  });

  it("limit review labels actual date, missing codes, truncation", () => {
    const cohort = Array.from({ length: 61 }, (_, i) => ({
      code: String(100000 + i), name: "测试股", yesterday_height: 1,
      pct: 1, open_pct: 0, limit_up_today: false,
      board_trade_return_pct: 1 }));
    const html = renderToString(<LimitReviewView data={{
      status: "ok", today: "2026-12-05",
      is_trading_day_today: false,
      actual_data_date: "2026-12-04", sample_date: "2026-12-03",
      sample_count: 62, matched_count: 61, missing_count: 1,
      missing_codes: ["000002"], today_limit_up: 0,
      snapshot_stock_count: 500,
      snapshot_note: "行情快照只有500只股票（不足1000只），结果不完整",
      data_notes: ["行情实际数据日期是2026-12-04，不是今天（2026-12-05）"],
      source_note: "数据来源：样本股来自本地落库的涨停集合",
      money_effect: {}, ladder: [], cohort, basis: {},
    }} />).replace(/<!-- -->/g, "");
    expect(html).toContain("非交易日");
    expect(html).toContain("行情实际数据日期 2026-12-04");
    expect(html).toContain("缺行情1只（000002）");
    expect(html).toContain("只显示前面60只，共61只");
    expect(html).toContain("本地落库");
    expect(html).toContain("无数据（空缺）");
    expect(html).not.toContain("无数据%");
  });

  it("reason card labels rumor and no catalyst", () => {
    const html = renderToString(<ReasonCardsView data={{
      basis: "传闻未证实不作利好",
      cards: [{ code: "000001", name: "测试股",
        latest: { kind_label: "急涨", time: "2026-12-07 10:00",
          pct: 5 },
        conclusion: "仅传闻未证实",
        conclusion_detail: "不作利好依据",
        evidence: [{ label: "传闻未证实", source: "rumor",
          relation: "异动前已知", title: "传闻获大单", url: "",
          time: "2026-12-07 09:00" }],
        policy_context: [], sector_evidence: [],
        sector_note: "板块归属无数据" }],
    }} />);
    expect(html).toContain("仅传闻未证实");
    expect(html).toContain("板块归属无数据");
  });

  it("event calendar shows per-category status incl source_down", () => {
    const html = renderToString(<EventCalendarView data={{
      basis: "取不到标source_down",
      categories: { unlock: { label: "限售解禁", status: "ok",
          count: 1, total: 1 },
        earnings: { label: "财报预约披露", status: "source_down",
          count: 0, total: null, error: "down" } },
      events: [{ date: "2026-12-10", category_label: "限售解禁",
        name: "测试股", code: "000001", title: "解禁60亿元",
        detail: "", risk: "高", source: "东方财富" }],
    }} />);
    expect(html).toContain("source_down");
    expect(html).toContain("解禁60亿元");
  });

  it("screener page and valuation view render", () => {
    expect(renderToString(<ScreenerPage />)).toContain("一句话选股");
    const html = renderToString(<ValuationView data={{
      code: "600519", basis: "按披露日对齐",
      history: { pe: { status: "ok", current: 20,
          percentile_pct: 30, median: 25, samples: 1000,
          from: "2022-01-01", to: "2026-12-07" },
        pb: { status: "insufficient_data", samples: 10,
          detail: "样本不足" } },
      industry: { status: "ok", board_name: "白酒",
        pe: { median: 22, deviation_pct: -9.1 },
        pb: { median: 8, deviation_pct: 5 } },
      errors: [],
    }} />);
    expect(html).toContain("估值相对坐标");
    expect(html).toContain("历史分位");
    // 末日无效：当前列显示原因，不拿历史最后值冒充当前。
    const stale = renderToString(<ValuationView data={{
      code: "600519", basis: "按披露日对齐",
      history: { pe: { status: "current_unavailable", current: null,
          current_detail: "2025-04-02当前值无数据：最新日TTM每股收益缺失或非正",
          percentile_pct: null,
          detail: "历史分布截至2025-04-01，不冒充当前值",
          median: 10, samples: 72,
          from: "2025-01-20", to: "2025-04-01" },
        pb: { status: "ok", current: 2, percentile_pct: 50,
          median: 2, samples: 73,
          from: "2025-01-20", to: "2025-04-02" } },
      industry: { status: "no_data" },
      errors: [],
    }} />);
    expect(stale).toContain("当前值无数据");
    expect(stale).toContain("截至2025-04-01");
  });

  it("hash routes for new tabs", () => {
    for (const tab of ["limitreview", "reasons", "screener",
                       "events", "valuation"]) {
      expect(TABS).toContain(tab);
      expect(tabFromHash(`#/${tab}`)).toBe(tab);
    }
  });
});
