import type { Overview } from "../api";
import type { Tab } from "../lib/useHashRoute";

const NAV: [Tab, string][] = [["dashboard", "市场驾驶舱"],
  ["boards", "板块"], ["stock", "个股"], ["knowledge", "知识库"],
  ["analysis", "事件分析"], ["picks", "AI自动分析"],
  ["capital", "机构与主力信号"], ["notes", "研究笔记"],
  ["lab", "策略实验室"], ["sources", "数据源状态"],
  ["positions", "持仓纪律"],
  ["calibration", "选股校准"],
  ["auction", "竞价分析"],
  ["sentiment", "情绪温度"],
  ["announcements", "公告解析"],
  ["limitreview", "涨停复盘"], ["reasons", "异动原因"],
  ["screener", "条件选股"], ["events", "事件日历"],
  ["valuation", "估值坐标"]];

export function Header({ tab, onNavigate, ov, sseLive, downside,
  onDownside }: {
  tab: Tab; onNavigate: (t: Tab) => void; ov: Overview | null;
  sseLive: boolean; downside: boolean;
  onDownside: (v: boolean) => void;
}) {
  return (
    <header>
      <h1>观澜 · A股实时投研工作台</h1>
      <nav>
        {NAV.map(([k, label]) => (
          <a key={k} href={`#/${k}`}
            className={tab === k ? "nav-link active" : "nav-link"}
            onClick={(e) => { e.preventDefault(); onNavigate(k); }}>
            {label}</a>
        ))}
      </nav>
      <span className="muted">
        {ov?.collecting ? "采集中" : "非交易时段/未采集"} · 更新{" "}
        {ov?.updated_at ?? "-"} · SSE{sseLive ? "已连接" : "断开(轮询兜底)"}
      </span>
      <label className="muted ml-12">
        <input type="checkbox" checked={downside}
          onChange={(e) => onDownside(e.target.checked)} />
        {" "}下跌异动（默认关）
      </label>
    </header>
  );
}
