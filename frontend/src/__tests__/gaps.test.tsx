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
  });

  it("hash routes for new tabs", () => {
    for (const tab of ["limitreview", "reasons", "screener",
                       "events", "valuation"]) {
      expect(TABS).toContain(tab);
      expect(tabFromHash(`#/${tab}`)).toBe(tab);
    }
  });
});
