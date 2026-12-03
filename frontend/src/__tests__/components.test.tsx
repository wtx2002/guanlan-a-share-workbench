import { describe, expect, it } from "vitest";
import { renderToString } from "react-dom/server";
import type { Board, ResearchReport, WatchItem } from "../api";
import { BoardTable } from "../components/BoardTable";
import { ReportSections } from "../components/ReportSections";
import { BoardConstituentsPanel }
  from "../components/BoardConstituentsPanel";
import { WatchlistTable } from "../components/WatchlistTable";

const board: Board = { code: "new_blhy", kind: "industry", name: "玻璃行业",
  count: 19, pct: 0.79, amount: 4.36e9, leader: "凯盛新能",
  leader_pct: 2.8, leader_symbol: "sh600876" };

describe("component smoke (SSR, no network)", () => {
  it("BoardTable renders board, leader and drill hint", () => {
    const html = renderToString(
      <BoardTable title="行业板块" items={[board]} onSelect={() => {}} />);
    expect(html).toContain("玻璃行业");
    expect(html).toContain("凯盛新能");
    expect(html).toContain("成分股下钻");
  });
  it("BoardTable empty state is explicit", () => {
    const html = renderToString(
      <BoardTable title="概念板块" items={[]} />);
    expect(html).toContain("暂无板块数据");
  });
  it("constituents panel without selection prompts to click", () => {
    const html = renderToString(<BoardConstituentsPanel board={null} />);
    expect(html).toContain("点击上方任一板块");
  });
  it("constituents panel shows loading, not fake rows", () => {
    const html = renderToString(
      <BoardConstituentsPanel board={board}
        fetcher={() => new Promise(() => {})} />);
    expect(html).toContain("玻璃行业");
    expect(html).toContain("加载中");
  });
  it("WatchlistTable renders quote and no-snapshot label", () => {
    const watch: WatchItem[] = [
      { symbol: "sh600519", code: "600519", name: "贵州茅台",
        added_at: 0, quote: { symbol: "sh600519", code: "600519",
          name: "贵州茅台", price: 1500, pct: 1.25, amount: 1e9,
          high: 0, low: 0, open: 0, prev_close: 0 } },
      { symbol: "sz000001", code: "000001", name: "", added_at: 0,
        quote: null }];
    const html = renderToString(
      <WatchlistTable watch={watch} onRemove={() => {}} />);
    expect(html).toContain("贵州茅台");
    expect(html).toContain("+1.25%");
    expect(html).toContain("无快照");
  });
  it("WatchlistTable empty renders nothing", () => {
    expect(renderToString(<WatchlistTable watch={[]} />)).toBe("");
  });
});

describe("ReportSections plain summary placement", () => {
  const base: ResearchReport = {
    engine: "rule", engine_note: "规则", score: 56.9, verdict: "中性观察",
    plain_summary: "现在姿态是中性观察。盯：信号。离场：证伪就走。仓位只能轻。",
    sections: [
      { title: "策略纪律与姿态", body: "姿态正文" },
      { title: "大白话总结",
        body: "现在姿态是中性观察。盯：信号。离场：证伪就走。仓位只能轻。" },
      { title: "风控提醒", body: "排雷优先。" },
    ],
    evidence: [], disclaimer: "非投资建议",
  };
  it("shows plain summary once, after analysis, before risk reminder", () => {
    const html = renderToString(<ReportSections report={base} />);
    expect(html.indexOf("策略纪律与姿态"))
      .toBeLessThan(html.indexOf("大白话总结"));
    expect(html.indexOf("大白话总结")).toBeLessThan(html.indexOf("风控提醒"));
    expect(html.split("仓位只能轻").length - 1).toBe(1);
  });
  it("does not duplicate rule plain when LLM text already has its own", () => {
    const llm: ResearchReport = { ...base, engine: "llm", sections: [
      { title: "LLM研报（五维）",
        body: "五维正文。大白话总结：LLM版。风控提醒：一句。" },
      { title: "证伪死穴（规则复核）", body: "风险。" },
    ] };
    const html = renderToString(<ReportSections report={llm} />);
    expect(html).toContain("LLM版");
    expect(html).not.toContain("仓位只能轻");
  });
  it("falls back to plain_summary when LLM text omits the segment", () => {
    const llm: ResearchReport = { ...base, engine: "llm", sections: [
      { title: "LLM研报（五维）", body: "只有五维正文。" },
    ] };
    const html = renderToString(<ReportSections report={llm} />);
    expect(html).toContain("大白话总结");
    expect(html).toContain("仓位只能轻");
  });
});
