import { describe, expect, it } from "vitest";
import { renderToString } from "react-dom/server";
import { codeToSymbol, isSearchHotkey, parseTags, stockHash,
  symbolFromHash } from "../lib/stock";
import { drawdownSeries, klineBasisLabel, movingAverage,
  vwapSeries } from "../lib/chartMath";
import { effectiveInterval } from "../hooks/usePoll";
import { StockLink } from "../components/StockLink";
import { EvidenceTable } from "../components/EvidenceTable";
import { AnalysisPage } from "../pages/AnalysisPage";
import { SourcesPage } from "../pages/SourcesPage";
import { PicksHistoryPanels } from "../components/PicksHistoryPanels";
import { NotesEditor } from "../components/NotesEditor";
import { HypothesisPanel } from "../components/HypothesisPanel";

describe("stock identity / deep links", () => {
  it("maps codes like backend (920 -> bj, index rejected)", () => {
    expect(codeToSymbol("920001")).toBe("bj920001");
    expect(codeToSymbol("600519")).toBe("sh600519");
    expect(codeToSymbol("000001")).toBe("sz000001");
    expect(codeToSymbol("sh000001")).toBe("");
    expect(stockHash("002439")).toBe("#/stock/sz002439");
    expect(symbolFromHash("#/stock/sh600519")).toBe("sh600519");
    expect(symbolFromHash("#/stock")).toBe("");
  });
  it("StockLink renders a real #/stock/{symbol} href", () => {
    const html = renderToString(
      <StockLink symbol="603583">捷昌驱动</StockLink>);
    expect(html).toContain('href="#/stock/sh603583"');
    expect(html).toContain("捷昌驱动");
  });
  it("hotkeys: Ctrl+K anywhere, / only outside text fields", () => {
    expect(isSearchHotkey({ key: "k", ctrlKey: true })).toBe(true);
    expect(isSearchHotkey({ key: "/" })).toBe(true);
    expect(isSearchHotkey({ key: "/",
      target: { tagName: "INPUT" } })).toBe(false);
    expect(isSearchHotkey({ key: "a" })).toBe(false);
  });
  it("parseTags splits and dedupes", () => {
    expect(parseTags("趋势, 证伪，趋势")).toEqual(["趋势", "证伪"]);
  });
});

describe("polling by tab + visibility", () => {
  it("disabled tab does not poll; hidden slows 6x", () => {
    expect(effectiveInterval(5000, false, true)).toBeNull();
    expect(effectiveInterval(5000, true, true)).toBe(5000);
    expect(effectiveInterval(5000, true, false)).toBe(30000);
  });
});

describe("chart math", () => {
  it("moving average nulls until window fills", () => {
    expect(movingAverage([1, 2, 3, 4], 2)).toEqual([null, 1.5, 2.5, 3.5]);
    expect(movingAverage([1, 2], 60)).toEqual([null, null]);
  });
  it("drawdown from running peak", () => {
    expect(drawdownSeries([100, 120, 90, 120]))
      .toEqual([0, 0, -25, 0]);
  });
  it("VWAP from cumulative volume; missing volume stays null", () => {
    const pts = [{ time: "t1", price: 10, volume: 100 },
      { time: "t2", price: 12, volume: 300 }];
    expect(vwapSeries(pts)).toEqual([10, (10 * 100 + 12 * 200) / 300]);
    expect(vwapSeries([{ time: "t", price: 10 }])).toEqual([null]);
  });
  it("kline basis label never claims qfq for Sina fallback", () => {
    expect(klineBasisLabel("sina")).toContain("未复权");
    expect(klineBasisLabel("tencent_raw+qfq")).toContain("前复权");
    expect(klineBasisLabel(undefined)).toContain("未知");
  });
});

describe("phase2 panels (SSR)", () => {
  it("evidence table shows chapter + page citation", () => {
    const html = renderToString(<EvidenceTable evidence={[
      { id: "f1", kind: "document", text: "导入章节证据",
        citation: { document: "某书", chapter: "第三章", page: 42,
          doc_version: 2, index_version: 3 } },
      { id: "f2", kind: "quote", text: "现价证据" },
    ]} />);
    expect(html).toContain("f1");
    expect(html).toContain("第三章");
    expect(html).toContain("第42页");
  });
  it("AnalysisPage downside anomaly is not hardcoded up/red", () => {
    const html = renderToString(<AnalysisPage analysis={{
      news: [], anomalies: [{ kind: "drop", code: "000001",
        name: "平安银行", pct: -3.2, ts: 0, source: "sina", time: "",
        text: "", score: 0, keywords: [], stocks: [], tags: [],
        related_knowledge: [] }],
    }} />);
    expect(html).toContain('class="down"');
    expect(html).toContain('href="#/stock/sz000001"');
  });
  it("SourcesPage is structured table, not raw JSON", () => {
    const html = renderToString(<SourcesPage
      data={{ items: [{ source: "sina", ok: true,
          last_success: "2026-12-03 15:00", last_error: null,
          latency_ms: 120 }],
        collecting: false, market_updated_at: null,
        news_updated_at: null }}
      restoreMsg="" onRestore={() => {}} />);
    expect(html).toContain("sina");
    expect(html).toContain("120ms");
    expect(html).toContain("系统自检");
    expect(html).toContain("盘中采集验收");
    expect(html).toContain("研报留档核验");
    expect(html).not.toContain("&quot;source&quot;");
  });
  it("picks history empty state is explicit, not fabricated", () => {
    const html = renderToString(<PicksHistoryPanels />);
    expect(html).toContain("暂无已保存榜单快照");
  });
  it("notes editor shows tags + bound stock link", () => {
    const html = renderToString(<NotesEditor
      notes={[{ id: 1, ts: 0, title: "复盘", body: "正文",
        tags: ["趋势"], symbol: "sh600519" }]}
      onChanged={() => {}} />);
    expect(html).toContain("趋势");
    expect(html).toContain('href="#/stock/sh600519"');
    expect(html).toContain("编辑");
  });
  it("hypothesis panel offers create/confirm/refute form", () => {
    const html = renderToString(
      <HypothesisPanel symbol="sh600519" />);
    expect(html).toContain("研究假设卡片");
    expect(html).toContain("新建假设");
    expect(html).toContain("证伪条件");
  });
  it("CSS no longer stretches checkboxes to 280px", async () => {
    const fs = await import("node:fs" as string) as
      { readFileSync: (p: string, enc: string) => string };
    const path = await import("node:path" as string) as
      { join: (...parts: string[]) => string };
    const cwd = (globalThis as unknown as
      { process: { cwd: () => string } }).process.cwd();
    const css = fs.readFileSync(
      path.join(cwd, "src", "styles.css"), "utf8");
    expect(css).toContain('input:not([type="checkbox"])');
    expect(css).toContain("button.active");
    expect(css).not.toMatch(/^input \{[^}]*width: 280px/m);
  });
});
