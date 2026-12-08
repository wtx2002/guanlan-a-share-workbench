import { describe, expect, it } from "vitest";
import { renderToString } from "react-dom/server";
import type { StockEvidence } from "../api";
import { StockEvidenceView } from "../components/StockEvidencePanel";

const base: StockEvidence = {
  code: "600519",
  holder: {
    status: "ok", source: "东方财富股东户数表（历史披露）",
    cached: true, stale: false, fetched_at: "2026-12-08T10:00:00",
    error: null,
    latest: { report_date: "2026-09-30",
      notice_date: "2026-10-25", holder_num: 90000 },
    previous: { report_date: "2026-06-30",
      notice_date: "2026-08-20", holder_num: 100000 },
    change: -10000, change_pct: -10, periods: 64,
    note: "披露间隔不固定，下面是对照上一次披露，不是固定一季环比；只作筹码集中度参考，不进评分和护栏。",
  },
  broker_reports: {
    status: "ok", source: "东方财富券商研报列表（只接这一路）",
    cached: false, stale: false, fetched_at: "2026-12-08T10:00:01",
    error: null, total: 25, shown: 1,
    items: [{ publish_date: "2026-12-01", org_name: "某证券",
      rating: "买入", title: "测试研报",
      forecast_eps: { this_year: 1.2, next_year: 1.5,
        next_two_year: null } }],
    note: "评级和盈利预测是机构观点，不是事实；只展示，不进护栏和评分。近两年共25条，只显示最近1条，其余24条没显示。",
  },
  disclaimer: "股东户数和券商研报只作展示参考，不进评分和护栏；缺数据明示空缺，不编数。",
};

describe("StockEvidencePanel", () => {
  it("shows holder dates, cache, report rating and forecast basis", () => {
    const html = renderToString(<StockEvidenceView data={base} />)
      .replace(/<!-- -->/g, "");
    expect(html).toContain("最新报告期 2026-09-30");
    expect(html).toContain("对照上期 2026-06-30");
    expect(html).toContain("披露间隔不固定");
    expect(html).toContain("这次显示的是缓存，没有重新去抓");
    expect(html).toContain("某证券");
    expect(html).toContain("评级 买入");
    expect(html).toContain("机构预测每股收益（机构观点，不是事实）");
    expect(html).toContain("其余24条没显示");
    expect(html).toContain("不进评分和护栏");
  });

  it("missing sections are labelled empty, not fabricated", () => {
    const data: StockEvidence = { ...base,
      holder: { ...base.holder, status: "source_down",
        latest: null, previous: null, change: null,
        change_pct: null, error: "down" },
      broker_reports: { ...base.broker_reports,
        status: "no_data", total: 0, shown: 0, items: [] } };
    const html = renderToString(<StockEvidenceView data={data} />);
    expect(html).toContain("股东户数无数据（空缺），没有编数");
    expect(html).toContain("券商研报无数据（空缺），没有编数");
  });
});
