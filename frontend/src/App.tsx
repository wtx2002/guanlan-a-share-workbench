import { Suspense, lazy, useEffect, useRef, useState, type ComponentType } from "react";
import { api, api2, api3, api4, api5, AnalysisCard, Anomaly, AnomalyStats, BacktestResult, Board, CapitalSignals, FinancialCheck, KbEntry, KBar, MinutePoint, NewsItem, Note, Overview, Picks, PriceAlert, Quote, ResearchReport, WatchItem } from "./api";
import { cls, heatColor, pct, yi } from "./lib/format";
import { CREDIBILITY_LABEL, KIND_LABEL, SOURCE_LABEL } from "./lib/labels";
import { usePoll } from "./hooks/usePoll";
import { BoardTable } from "./components/BoardTable";
import { ReportSections } from "./components/ReportSections";
import { BoardConstituentsPanel } from "./components/BoardConstituentsPanel";
import { WatchlistTable } from "./components/WatchlistTable";
import { PriceAlertsPanel } from "./components/PriceAlertsPanel";
import { StockEvidencePanel } from "./components/StockEvidencePanel";
import { Header } from "./components/Header";
import { useHashRoute } from "./lib/useHashRoute";
import { codeToSymbol } from "./lib/stock";
import { StockLink } from "./components/StockLink";
import { GlobalSearch } from "./components/GlobalSearch";
import { EvidenceTable } from "./components/EvidenceTable";
import { HypothesisPanel } from "./components/HypothesisPanel";
import { NotesEditor } from "./components/NotesEditor";

// PR4: lazy-load pages + ECharts so first paint stays light.
const lazyPage = (load: () => Promise<Record<string, unknown>>, name: string) =>
  lazy(() => load().then((m) => ({
    default: m[name] as ComponentType<Record<string, unknown>>,
  })));
const KnowledgePage = lazyPage(() => import("./pages/KnowledgePage"), "KnowledgePage");
const NotesPage = lazyPage(() => import("./pages/NotesPage"), "NotesPage");
const LabPage = lazyPage(() => import("./pages/LabPage"), "LabPage");
const SourcesPage = lazyPage(() => import("./pages/SourcesPage"), "SourcesPage");
const AnalysisPage = lazyPage(() => import("./pages/AnalysisPage"), "AnalysisPage");
const PicksPage = lazyPage(() => import("./pages/PicksPage"), "PicksPage");
const CapitalPage = lazyPage(() => import("./pages/CapitalPage"), "CapitalPage");
const PositionsPage = lazyPage(() => import("./pages/FeaturesPages"), "PositionsPage");
const CalibrationPage = lazyPage(() => import("./pages/FeaturesPages"), "CalibrationPage");
const AuctionPage = lazyPage(() => import("./pages/FeaturesPages"), "AuctionPage");
const SentimentPage = lazyPage(() => import("./pages/FeaturesPages"), "SentimentPage");
const AnnouncementsPage = lazyPage(() => import("./pages/FeaturesPages"), "AnnouncementsPage");
const LimitReviewPage = lazyPage(() => import("./pages/GapsPages"), "LimitReviewPage");
const ReasonCardsPage = lazyPage(() => import("./pages/GapsPages"), "ReasonCardsPage");
const ScreenerPage = lazyPage(() => import("./pages/GapsPages"), "ScreenerPage");
const EventCalendarPage = lazyPage(() => import("./pages/GapsPages"), "EventCalendarPage");
const ValuationPage = lazyPage(() => import("./pages/GapsPages"), "ValuationPage");
const BreadthChart = lazyPage(() => import("./charts"), "BreadthChart");
const SectorBarChart = lazyPage(() => import("./charts"), "SectorBarChart");
const KlineChart = lazyPage(() => import("./charts"), "KlineChart");
const IntradayChart = lazyPage(() => import("./charts"), "IntradayChart");

// SSE 缓存与轮询结果合并：先去重、按时间倒序、再截断。
// 不能先拼缓存再 slice——缓存攒满 50 条旧推送时，断线期间
// 轮询捞回的新消息会被排在 50 名之后直接截掉。
export function mergeAnomalies(live: Anomaly[], polled: Anomaly[],
                               limit = 50): Anomaly[] {
  const seen = new Set<string>();
  return [...live, ...polled]
    .filter((a) => {
      const key = `${a.code}|${a.kind}|${a.ts}`;
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    })
    .sort((x, y) => (y.ts ?? 0) - (x.ts ?? 0))
    .slice(0, limit);
}

export function mergeNews(live: NewsItem[], polled: NewsItem[],
                          limit = 50): NewsItem[] {
  const seen = new Set<string>();
  return [...live, ...polled]
    .filter((n) => {
      const key = n.hash ?? `${n.time}|${n.text}`;
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    })
    // time 后端已归一化为 "YYYY-MM-DD HH:MM:SS"，字典序即时间序；
    // sort 稳定，同刻保持原有先后（推送在前）。
    .sort((x, y) => (x.time < y.time ? 1 : x.time > y.time ? -1 : 0))
    .slice(0, limit);
}

export default function App() {
  const [tab, setTab, routeSymbol, openStockRoute] = useHashRoute();
  const [sseLive, setSseLive] = useState(false);
  // Poll only what the active tab shows (Phase2); usePoll also
  // slows 6x while the document is hidden. SSE live -> slow
  // fallback only; SSE down -> fast poll.
  const onDash = tab === "dashboard";
  const overview = usePoll(api.overview, sseLive ? 30000 : 5000, [], onDash);
  const anomalies = usePoll(api.anomalies, sseLive ? 30000 : 5000, [], onDash);
  const events = usePoll(api.events, sseLive ? 60000 : 10000, [], onDash);
  const industry = usePoll(() => api.boards("industry"), 15000, [],
    onDash || tab === "boards");
  const concept = usePoll(() => api.boards("concept"), 15000, [],
    tab === "boards");
  const sources = usePoll(api.sources, sseLive ? 60000 : 10000, [],
    tab === "sources");
  const [kbCat, setKbCat] = useState("");
  const [kbQ, setKbQ] = useState("");
  const [kbItems, setKbItems] = useState<KbEntry[]>([]);
  const [kbCats, setKbCats] = useState<Record<string, string>>({});
  const [analysis, setAnalysis] = useState<Awaited<ReturnType<typeof api2.analysis>> | null>(null);
  const [notes, setNotes] = useState<Note[]>([]);
  const [btSymbol, setBtSymbol] = useState("600519");
  const [btStrategy, setBtStrategy] = useState("ma_breakout");
  const [btStrategies, setBtStrategies] = useState<{ id: string; label: string }[]>([]);
  const [btResult, setBtResult] = useState<BacktestResult | null>(null);
  const [btError, setBtError] = useState("");
  const [picks, setPicks] = useState<Picks | null>(null);
  const [picksError, setPicksError] = useState("");
  const [capital, setCapital] = useState<CapitalSignals | null>(null);
  const [capitalError, setCapitalError] = useState("");
  const [query, setQuery] = useState("");
  const [stock, setStock] = useState<Quote | null>(null);
  const [candidates, setCandidates] = useState<Quote[]>([]);
  const [searchMsg, setSearchMsg] = useState("");
  const [downside, setDownside] = useState(false);
  const [liveAnomalies, setLiveAnomalies] = useState<Anomaly[]>([]);
  const [liveNews, setLiveNews] = useState<NewsItem[]>([]);
  const [history, setHistory] = useState<MinutePoint[]>([]);
  const [watch, setWatch] = useState<WatchItem[]>([]);
  const [kline, setKline] = useState<KBar[]>([]);
  const [restoreMsg, setRestoreMsg] = useState("");
  const [finCheck, setFinCheck] = useState<FinancialCheck | null>(null);
  const [finError, setFinError] = useState("");
  const [bulletin, setBulletin] = useState("");
  const [anomStats, setAnomStats] = useState<AnomalyStats | null>(null);
  const [card, setCard] = useState<AnalysisCard | null>(null);
  const [selectedBoard, setSelectedBoard] = useState<Board | null>(null);
  const [report, setReport] = useState<ResearchReport | null>(null);
  const [alerts, setAlerts] = useState<PriceAlert[]>([]);
  const [alertMsg, setAlertMsg] = useState("");
  const [liveOverview, setLiveOverview] = useState<Overview | null>(null);
  const [klineSource, setKlineSource] = useState("");
  const [chartView, setChartView] = useState<"daily" | "intraday">("daily");
  const [asOf, setAsOf] = useState("");
  const [related, setRelated] = useState<{
    anomalies: Anomaly[]; news: NewsItem[] } | null>(null);
  const [stockNotes, setStockNotes] = useState<Note[]>([]);
  const [alertBanner, setAlertBanner] = useState("");
  const ov: Overview | null =
    liveOverview && (!overview.data?.updated_at
      || (liveOverview.updated_at ?? "") >= overview.data.updated_at)
      ? liveOverview : overview.data;
  const stockReq = useRef(0);
  // Financial wiring: checks and items are the same canonical list;
  // read whichever the payload carries so the list is never blank.
  const cardFin = card?.sections.financial;
  const cardFinItems = cardFin?.items?.length
    ? cardFin.items : cardFin?.checks ?? [];
  const finCheckItems = finCheck?.checks?.length
    ? finCheck.checks : finCheck?.items ?? [];

  // SSE realtime push (supplements polling; EventSource auto-reconnects)
  useEffect(() => {
    const es = new EventSource("/api/v1/stream");
    es.onopen = () => setSseLive(true);
    es.onerror = () => setSseLive(false);
    es.addEventListener("anomaly", (e) => {
      const a = JSON.parse((e as MessageEvent).data) as Anomaly;
      const key = `${a.code}|${a.kind}|${a.ts}`;
      setLiveAnomalies((prev) =>
        prev.some((x) => `${x.code}|${x.kind}|${x.ts}` === key)
          ? prev : [a, ...prev].slice(0, 50));
    });
    es.addEventListener("news", (e) => {
      const n = JSON.parse((e as MessageEvent).data) as NewsItem;
      const key = n.hash ?? `${n.time}|${n.text}`;
      setLiveNews((prev) =>
        prev.some((x) => (x.hash ?? `${x.time}|${x.text}`) === key)
          ? prev : [n, ...prev].slice(0, 50));
    });
    // market/alert were published but never listened to: overview
    // actually slowed down when SSE connected and price alerts
    // fired silently (diagnosis P0-7).
    es.addEventListener("market", (e) => {
      const m = JSON.parse((e as MessageEvent).data) as Overview;
      setLiveOverview(m);
      api3.watchlist().then((d) => setWatch(d.items)).catch(() => {});
    });
    es.addEventListener("alert", (e) => {
      const a = JSON.parse((e as MessageEvent).data) as PriceAlert;
      setAlertBanner(
        `价格预警触发：${a.name || a.symbol} ${a.direction_label ?? ""}` +
        `${a.price}（现价 ${a.current_price ?? "-"}）`);
      api5.alerts().then((d) => setAlerts(d.items)).catch(() => {});
    });
    api3.settings().then((s) => setDownside(s.downside_anomaly)).catch(() => {});
    api3.history().then((d) => setHistory(d.items)).catch(() => {});
    api3.watchlist().then((d) => setWatch(d.items)).catch(() => {});
    api5.alerts().then((d) => setAlerts(d.items)).catch(() => {});
    api4.anomalyStats().then(setAnomStats).catch(() => {});
    api4.picksBulletin().then((d) => setBulletin(d.text)).catch(() => {});
    return () => { es.close(); };
  }, []);

  // Dashboard-only refresh loops; hidden document slows them down.
  // While the live push is connected it already refreshes the
  // watchlist on every market push, so the 15s watchlist poll
  // would just duplicate that request; only poll it as fallback.
  useEffect(() => {
    if (tab !== "dashboard") return;
    const visible = () => document.visibilityState !== "hidden";
    const histId = setInterval(() => {
      if (visible())
        api3.history().then((d) => setHistory(d.items)).catch(() => {});
    }, 60000);
    const watchId = sseLive ? undefined : setInterval(() => {
      if (visible())
        api3.watchlist().then((d) => setWatch(d.items)).catch(() => {});
    }, 15000);
    return () => {
      clearInterval(histId);
      if (watchId) clearInterval(watchId);
    };
  }, [tab, sseLive]);

  useEffect(() => {
    if (tab === "knowledge")
      api2.knowledge(kbCat, kbQ).then((d) => {
        setKbItems(d.items); setKbCats(d.categories);
      }).catch(() => {});
    if (tab === "analysis") api2.analysis().then(setAnalysis).catch(() => {});
    if (tab === "picks" && !picks)
      api2.picks().then(setPicks).catch((e) => setPicksError(String(e)));
    if (tab === "capital" && !capital)
      api2.capital().then(setCapital).catch((e) => setCapitalError(String(e)));
    if (tab === "notes") api2.notes().then((d) => setNotes(d.items)).catch(() => {});
    if (tab === "lab" && !btStrategies.length)
      api2.strategies().then((d) => setBtStrategies(d.items)).catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab, kbCat]);

  async function runBacktest() {
    setBtError(""); setBtResult(null);
    try { setBtResult(await api2.backtest(btSymbol, btStrategy)); }
    catch (e) { setBtError(String(e)); }
  }

  function openStock(found: Quote) {
    const req = ++stockReq.current;  // stale responses must not win
    setStock(found); setFinCheck(null); setFinError(""); setKline([]);
    setKlineSource(""); setCard(null); setReport(null);
    setRelated(null); setStockNotes([]);
    api3.kline(found.symbol.slice(-6), 320)
      .then((d) => { if (stockReq.current === req) {
        setKline(d.bars); setKlineSource(d.source); } })
      .catch(() => {});
    api.stock(found.symbol)
      .then((d) => { if (stockReq.current === req)
        setRelated({ anomalies: d.anomalies, news: d.news }); })
      .catch(() => { if (stockReq.current === req)
        setRelated({ anomalies: [], news: [] }); });
    api2.notes(found.symbol)
      .then((d) => { if (stockReq.current === req)
        setStockNotes(d.items); })
      .catch(() => {});
    api2.financialCheck(found.symbol.slice(-6))
      .then((d) => { if (stockReq.current === req) setFinCheck(d); })
      .catch((e) => { if (stockReq.current === req) setFinError(String(e)); });
  }

  function openByCode(code: string) {
    // Deep link #/stock/{symbol}; the route effect below loads it.
    openStockRoute(codeToSymbol(code) || code);
  }

  // Route-driven stock loading: deep links, table clicks and
  // back/forward all land here.
  useEffect(() => {
    if (tab !== "stock" || !routeSymbol) return;
    if (stock?.symbol === routeSymbol) return;
    let alive = true;
    api.stock(routeSymbol)
      .then((d) => { if (alive) {
        openStock(d.quote);
        setRelated({ anomalies: d.anomalies, news: d.news });
      } })
      .catch(() => {
        // Fall back to search (off-hours listing differences).
        api.quotes(routeSymbol.slice(-6)).then((r) => {
          const hit = r.items.find((q) => q.symbol === routeSymbol)
            ?? r.items[0];
          if (alive && hit) openStock(hit);
          else if (alive) setSearchMsg(`未找到 ${routeSymbol}`);
        }).catch((e) => alive && setSearchMsg(`加载失败：${String(e)}`));
      });
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab, routeSymbol]);

  async function search() {
    if (!query.trim()) return;
    setSearchMsg("全市场搜索中…"); setCandidates([]);
    try {
      const r = await api.quotes(query.trim());
      setCandidates(r.items);
      if (!r.items.length) {
        setStock(null);
        setSearchMsg(`全市场未找到「${query.trim()}」，请检查名称或代码`);
        return;
      }
      setSearchMsg(r.items.length > 1
        ? `找到 ${r.items.length} 只，已打开最佳匹配，可点下方切换` : "");
      openStock(r.items[0]);
      openStockRoute(r.items[0].symbol);
    } catch (e) {
      setSearchMsg(`搜索失败：${String(e)}`);
    }
  }

  return (
    <>
      <GlobalSearch onOpen={openStockRoute} />
      <Header tab={tab} onNavigate={setTab} ov={ov} sseLive={sseLive}
        downside={downside} onDownside={async (v) => {
          setDownside(v);
          await api3.putSettings({ downside_anomaly: v }).catch(() => {});
        }} />
            <main><Suspense fallback={<div className="card">加载中…</div>}>
        {overview.error && <div className="card">后端未连接：{overview.error}</div>}
        {alertBanner && (
          <div className="card" role="alert">
            <b>{alertBanner}</b>
            <button className="ml-8" onClick={() => setAlertBanner("")}>
              知道了</button>
          </div>)}

        {tab === "dashboard" && ov && ov.stock_count === 0 && (
          <div className="card">
            暂无行情快照（非交易时段未采集，或数据源暂时失败）。
            交易时段周一至周五 9:30–11:30 / 13:00–15:00 自动采集；
            个股查询与财报核查不受影响。数据源状态页可看失败原因。
            自选与历史异动/新闻仍在下方展示。
          </div>
        )}
        {tab === "dashboard" && (
          <>
            {ov && ov.stock_count > 0 && (
            <section className="grid">
              {ov.indices.map((i) => (
                <div className="card" key={i.symbol}>
                  <h3>{i.name}</h3>
                  <div className="big">{i.price.toFixed(2)}</div>
                  <div className={cls(i.pct)}>{pct(i.pct)}</div>
                </div>
              ))}
              <div className="card"><h3>涨跌家数</h3>
                <div className="big"><span className="up">{ov.up}</span>
                  {" / "}<span className="down">{ov.down}</span></div>
                <div className="muted">平盘 {ov.flat} · 涨停附近 {ov.limit_up}</div>
              </div>
              <div className="card"><h3>全市场成交额</h3>
                <div className="big">{yi(ov.total_amount)}</div>
                <div className="muted">中位涨跌 {pct(ov.median_pct)} ·
                  股票 {ov.stock_count} 只</div>
              </div>
            </section>)}
            <section className="card">
              <BreadthChart items={history} />
            </section>
            <WatchlistTable watch={watch} onOpen={openByCode} onRemove={async (symbol) => {
              await api3.removeWatch(symbol);
              setWatch((await api3.watchlist()).items);
            }} />
            <section className="card">
              <h3>行业板块热力（红涨绿跌）</h3>
              <div className="heat">
                {(industry.data?.items ?? []).map((b: Board) => (
                  <div key={b.code} style={{ background: heatColor(b.pct),
                    cursor: "pointer" }}
                    onClick={() => { setSelectedBoard(b); setTab("boards"); }}>
                    <div>{b.name}</div>
                    <div>{pct(b.pct)}</div>
                    <div className="muted">龙头 {b.leader} {pct(b.leader_pct)}</div>
                  </div>
                ))}
              </div>
            </section>

            <section className="two-col">
              <div className="card">
                <h3>{downside ? "异动榜（含下跌）" : "上升异动榜（只报上升）"}</h3>
                <table><tbody>
                  {mergeAnomalies(liveAnomalies,
                      anomalies.data?.items ?? [])
                    .map((a: Anomaly, i: number) => (
                    <tr key={i} onClick={() => a.code && openByCode(a.code)}
                      style={a.code ? { cursor: "pointer" } : undefined}>
                      <td><span className="tag">{KIND_LABEL[a.kind] ?? a.kind}</span>
                        <StockLink symbol={a.code}>{a.name}{" "}
                          <span className="muted">{a.code}</span>
                        </StockLink></td>
                      <td className={cls(a.pct)}>{pct(a.pct)}</td>
                      <td className="muted">
                        {a.move_pct != null ? `3分钟 ${pct(a.move_pct)}` :
                          a.move_pp != null ? `3分钟 +${a.move_pp}pp` : ""}
                        {a.amount_inc ? ` · 增量${yi(a.amount_inc)}` : ""}
                        {a.leader ? ` · 龙头${a.leader}` : ""}
                      </td>
                    </tr>
                  ))}
                </tbody></table>
                {!(anomalies.data?.items.length) &&
                  <div className="muted">暂无异动（交易时段每15秒扫描）</div>}
                {anomStats && anomStats.total > 0 && (
                  <div className="muted mt-8">
                    异动历史统计：共{anomStats.total}条 ·
                    {Object.entries(anomStats.by_kind).map(([k, v]) =>
                      ` ${KIND_LABEL[k] ?? k}${v}`).join(" ·")}
                    {anomStats.top_stocks.length > 0 &&
                      ` · 高频：${anomStats.top_stocks.slice(0, 5)
                        .map((s) => `${s.name}×${s.count}`).join("、")}`}
                  </div>)}
              </div>
              <div className="card">
                <h3>利好新闻流（含公告/公司回复/传闻/舆情）</h3>
                {mergeNews(liveNews, events.data?.items ?? [])
                  .map((n: NewsItem, i: number) => (
                  <div className="news-item" key={i}>
                    <span className="muted">{n.time} · {SOURCE_LABEL[n.source] ?? n.source} · 分{n.score}</span>
                    {n.credibility && (
                      <span className={`cred cred-${n.credibility}`}>
                        {CREDIBILITY_LABEL[n.credibility] ?? n.credibility}
                      </span>)}
                    <div>{n.text}</div>
                    <div>{n.keywords.map((k) =>
                      <span className="tag" key={k}>{k}</span>)}
                      {(n.stocks ?? []).map((st) => (
                        <span className="tag" key={st.symbol}>
                          <StockLink symbol={st.symbol}>
                            {st.name || st.symbol}</StockLink>
                        </span>))}</div>
                  </div>
                ))}
                {!(events.data?.items.length) &&
                  <div className="muted">暂无利好催化新闻</div>}
              </div>
            </section>
          </>
        )}

        {tab === "boards" && (
          <>
          <section className="two-col">
            <div className="card">
              <SectorBarChart items={industry.data?.items ?? []}
                title="行业板块涨幅 Top15" />
            </div>
            <div className="card">
              <SectorBarChart items={concept.data?.items ?? []}
                title="概念板块涨幅 Top15" />
            </div>
          </section>
          <section className="two-col">
            <BoardTable title="行业板块" items={industry.data?.items ?? []}
              selected={selectedBoard?.code} onSelect={setSelectedBoard} />
            <BoardTable title="概念板块" items={concept.data?.items ?? []}
              selected={selectedBoard?.code} onSelect={setSelectedBoard} />
          </section>
          <BoardConstituentsPanel board={selectedBoard}
            onOpenStock={(q) => { openStock(q);
              openStockRoute(q.symbol); }} />
          </>
        )}

        {tab === "stock" && (
          <section className="card">
            <h3>个股查询（全市场按代码或名称模糊搜索）</h3>
            <input value={query} onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && search()}
              placeholder="如 002421、达实智能、达实" />
            <button onClick={search} className="ml-8">查询</button>
            {searchMsg && <div className="muted mt-8">
              {searchMsg}</div>}
            {candidates.length > 1 && (
              <div className="mt-8">
                {candidates.map((c) => (
                  <button key={c.symbol}
                    className={`chip-btn${stock?.symbol === c.symbol ? " active" : ""}`}
                    onClick={() => { openStock(c);
                      openStockRoute(c.symbol); }}>
                    {c.name} {c.code}
                    <span className={cls(c.pct)}> {pct(c.pct)}</span>
                  </button>
                ))}
              </div>
            )}
            {stock && (
              <div className="mt-16">
                <div className="big">{stock.name}
                  <span className="muted"> {stock.symbol}</span></div>
                <div className={`${cls(stock.pct)} price-big`}>
                  {stock.price.toFixed(2)} {pct(stock.pct)}</div>
                <button onClick={async () => {
                  await api3.addWatch(stock.symbol, stock.name);
                  setWatch((await api3.watchlist()).items);
                }}>加入自选</button>
                <span className="ml-12 muted">as_of回放</span>
                <input type="datetime-local" value={asOf}
                  onChange={(e) => setAsOf(e.target.value)}
                  className="ml-8" style={{ width: 200 }} />
                {asOf && <button className="ml-8"
                  onClick={() => setAsOf("")}>清除回放</button>}
                <button className="ml-8" onClick={() => {
                  setCard(null); setReport(null);
                  const req = stockReq.current;
                  api4.analysisCard(stock.symbol, asOf)
                    .then((d) => { if (stockReq.current === req) setCard(d); })
                    .catch((e) => setSearchMsg(String(e)));
                }}>分析卡</button>
                <button className="ml-8" onClick={() => {
                  const req = stockReq.current;
                  api4.researchReport(stock.symbol, asOf)
                    .then((d) => { if (stockReq.current === req) setReport(d); })
                    .catch((e) => setSearchMsg(String(e)));
                }}>规则研报</button>
                {card && (
                  <div className="mt-12">
                    <b>分析卡：综合分{card.score} · {card.verdict}</b>
                    <div className="muted">财报{card.sections.financial.status}
                      {(cardFin?.report_period || cardFin?.reportName) &&
                        ` · ${cardFin.report_period || cardFin.reportName}`}
                      {cardFin?.counts &&
                        ` · 健康${cardFin.counts.ok}/关注${cardFin.counts.warn}` +
                        `/异常${cardFin.counts.bad}/无数据${cardFin.counts.missing}`}
                      · 机构{card.sections.capital.status}
                      {card.sections.capital.institution_net_yi != null &&
                        ` 净额${card.sections.capital.institution_net_yi}亿`}
                    </div>
                    {cardFinItems.length > 0 ? (
                      <table><tbody>
                        {cardFinItems.map((c) => (
                          <tr key={c.name}>
                            <td>{c.name}</td>
                            <td className={c.label === "健康" ? "up"
                              : c.label === "异常" ? "down" : ""}>
                              <b>{c.label}</b></td>
                            <td>{c.detail}
                              {c.kb && <span className="muted"> [{c.kb}]</span>}
                            </td>
                          </tr>
                        ))}
                      </tbody></table>
                    ) : card.sections.financial.status === "已核查" && (
                      <div className="muted">财报核查无条目（数据缺失，未编造）</div>
                    )}
                    {card.sections.news.map((n, i) => (
                      <div className="news-item" key={i}>
                        <span className="tag">{n.label}</span>{n.text}
                      </div>))}
                    <div>风险：{card.risks.join("；")}</div>
                    {card.knowledge.related.map((k) => (
                      <div className="muted" key={k.id}>
                        📚 {k.title}：{k.core}</div>))}
                    {card.sections.trend?.source_records?.length ? (
                      <div className="muted">行情来源：
                        {card.sections.trend.source_records.map((r) =>
                          `${r.segment}=${r.source}` +
                          `${r.granularity ? `(${r.granularity})` : ""}` +
                          `${r.status !== "used" ? `[${r.status}]` : ""}` +
                          `${r.fallback_reason ? `：${r.fallback_reason}` : ""}`
                        ).join("；")}
                      </div>) : null}
                    {card.plain_summary && (
                      <div><b>大白话总结</b>：{card.plain_summary}</div>)}
                    {(card.research_as_of || card.as_of_note) && (
                      <div className="muted">
                        研究时点 {card.research_as_of ?? "-"}
                        {card.as_of_note ? ` · ${card.as_of_note}` : ""}
                        {card.insufficient_data
                          ? " · 历史快照不足（insufficient_data）" : ""}
                      </div>)}
                    <EvidenceTable evidence={card.evidence}
                      title="分析卡证据脚注" />
                  </div>)}
                {report && (
                  <div className="mt-12">
                    <b>研报（{report.engine_note}）</b>
                    <ReportSections report={report} />
                    {(report.research_as_of || report.as_of_note) && (
                      <div className="muted">
                        研究时点 {report.research_as_of ?? "-"}
                        {report.as_of_note
                          ? ` · ${report.as_of_note}` : ""}
                      </div>)}
                    <EvidenceTable evidence={report.evidence}
                      title="研报证据脚注" />
                    <div className="muted">{report.disclaimer}</div>
                  </div>)}
                <div className="mt-12">
                  <button className={chartView === "daily" ? "active" : ""}
                    onClick={() => setChartView("daily")}>日K</button>
                  <button className={`ml-8${
                    chartView === "intraday" ? " active" : ""}`}
                    onClick={() => {
                      setChartView("intraday");
                      if (!card) {
                        const req = stockReq.current;
                        api4.analysisCard(stock.symbol, asOf)
                          .then((d) => { if (stockReq.current === req)
                            setCard(d); })
                          .catch((e) => setSearchMsg(String(e)));
                      }
                    }}>分时/VWAP</button>
                </div>
                {chartView === "daily" ? (
                  <KlineChart bars={kline} name={stock.name}
                    source={klineSource} />
                ) : (
                  <IntradayChart name={stock.name}
                    points={card?.sections.trend?.intraday?.points ?? []}
                    sourceLabel={[
                      card?.sections.trend?.intraday?.source,
                      card?.sections.trend?.intraday?.interval_minutes
                        ? `${card.sections.trend.intraday
                            .interval_minutes}分钟` : "",
                    ].filter(Boolean).join(" · ") || undefined} />
                )}
                <table><tbody>
                  <tr><td>今开</td><td>{stock.open}</td>
                    <td>昨收</td><td>{stock.prev_close}</td></tr>
                  <tr><td>最高</td><td>{stock.high}</td>
                    <td>最低</td><td>{stock.low}</td></tr>
                  <tr><td>成交额</td><td>{yi(stock.amount)}</td>
                    <td></td><td></td></tr>
                </tbody></table>
                <h4 className="mt-20">财报核查
                  {finCheck && <span className="muted">
                    {" "}· {finCheck.report_period || finCheck.reportName}
                    （披露 {finCheck.notice_date}）
                    {finCheck.counts &&
                      ` · 健康${finCheck.counts.ok}/关注${finCheck.counts.warn}` +
                      `/异常${finCheck.counts.bad}/无数据${finCheck.counts.missing}`}
                  </span>}</h4>
                {finError && <div className="muted">
                  财报数据源失败，未编造数据：{finError}</div>}
                {!finCheck && !finError &&
                  <div className="muted">财报核查加载中…</div>}
                {finCheck && (
                  <>
                    {finCheckItems.length > 0 ? (
                    <table><tbody>
                      {finCheckItems.map((c) => (
                        <tr key={c.name}>
                          <td>{c.name}</td>
                          <td className={c.label === "健康" ? "up"
                            : c.label === "异常" ? "down" : ""}>
                            <b>{c.label}</b></td>
                          <td>{c.detail}
                            {c.kb && <span className="muted"> [{c.kb}]</span>}
                          </td>
                        </tr>
                      ))}
                    </tbody></table>
                    ) : (
                      <div className="muted">财报核查无条目（数据缺失，未编造）</div>
                    )}
                    <div className="muted mt-8">
                      {finCheck.source} · 更新 {finCheck.updated_at} ·
                      {finCheck.disclaimer}</div>
                  </>
                )}
                <StockEvidencePanel code={stock.code} />
              </div>
            )}
            {stock && (
              <>
                <section className="two-col mt-16">
                  <div className="card">
                    <h3>关联异动</h3>
                    {(related?.anomalies ?? []).map((a, i) => (
                      <div className="news-item" key={i}>
                        <span className="tag">
                          {KIND_LABEL[a.kind] ?? a.kind}</span>
                        {a.name} <span className={cls(a.pct)}>
                          {pct(a.pct)}</span>
                      </div>))}
                    {related && !related.anomalies.length &&
                      <div className="muted">暂无关联异动</div>}
                    {!related && <div className="muted">加载中…</div>}
                  </div>
                  <div className="card">
                    <h3>关联新闻</h3>
                    {(related?.news ?? []).map((n, i) => (
                      <div className="news-item" key={i}>
                        <span className="muted">{n.time} ·{" "}
                          {SOURCE_LABEL[n.source] ?? n.source}</span>
                        {n.credibility && (
                          <span className={`cred cred-${n.credibility}`}>
                            {CREDIBILITY_LABEL[n.credibility]
                              ?? n.credibility}</span>)}
                        <div>{n.text}</div>
                      </div>))}
                    {related && !related.news.length &&
                      <div className="muted">暂无关联新闻</div>}
                    {!related && <div className="muted">加载中…</div>}
                  </div>
                </section>
                <HypothesisPanel symbol={stock.symbol} />
                <div className="mt-16">
                  <h4>关联笔记（绑定 {stock.symbol}）</h4>
                  <NotesEditor notes={stockNotes}
                    fixedSymbol={stock.symbol}
                    onChanged={() => api2.notes(stock.symbol)
                      .then((d) => setStockNotes(d.items))
                      .catch(() => {})} />
                </div>
              </>
            )}
            <PriceAlertsPanel stock={stock} alerts={alerts} msg={alertMsg}
              onCreate={async (direction, price, note) => {
                if (!stock) return;
                try {
                  await api5.createAlert(stock.symbol, stock.name,
                    direction, price, note);
                  setAlerts((await api5.alerts()).items);
                  setAlertMsg("预警已创建（只提醒，不自动下单）");
                } catch (e) { setAlertMsg(`创建失败：${String(e)}`); }
              }}
              onRemove={async (id) => {
                await api5.deleteAlert(id).catch(() => {});
                setAlerts((await api5.alerts()).items);
              }} />
          </section>
        )}


        {tab === "knowledge" && (
          <KnowledgePage cats={kbCats} cat={kbCat} setCat={setKbCat}
            q={kbQ} setQ={setKbQ} items={kbItems}
            onSearch={() => api2.knowledge(kbCat, kbQ)
              .then((d) => setKbItems(d.items))} />
        )}

        
        {tab === "analysis" && <AnalysisPage analysis={analysis} />}

        {tab === "picks" && (
          <PicksPage picks={picks} error={picksError}
            bulletin={bulletin}
            onRefresh={() => {
              setPicksError("");
              api2.picks(true).then(setPicks)
                .catch((e) => setPicksError(String(e)));
            }}
            onDaily={() => {
              api4.picksDaily().then((d) => setBulletin(d.text))
                .catch((e) => setPicksError(String(e)));
            }} />
        )}

        {tab === "capital" && (
          <CapitalPage capital={capital} error={capitalError}
            onRefresh={() => {
              setCapitalError("");
              api2.capital(true).then(setCapital)
                .catch((e) => setCapitalError(String(e)));
            }} />
        )}

        {tab === "notes" && (
          <NotesPage notes={notes}
            onChanged={async () =>
              setNotes((await api2.notes()).items)} />
        )}

        
        {tab === "lab" && (
          <LabPage symbol={btSymbol} setSymbol={setBtSymbol}
            strategy={btStrategy} setStrategy={setBtStrategy}
            strategies={btStrategies} onRun={runBacktest}
            error={btError} result={btResult} />
        )}

        
        {tab === "positions" && <PositionsPage />}
        {tab === "calibration" && <CalibrationPage />}
        {tab === "auction" && <AuctionPage />}
        {tab === "sentiment" && <SentimentPage />}
        {tab === "announcements" && <AnnouncementsPage />}
        {tab === "limitreview" && <LimitReviewPage />}
        {tab === "reasons" && <ReasonCardsPage />}
        {tab === "screener" && <ScreenerPage />}
        {tab === "events" && <EventCalendarPage />}
        {tab === "valuation" && <ValuationPage />}
        {tab === "sources" && (
          <SourcesPage data={sources.data} restoreMsg={restoreMsg}
            onRestore={async (f: File) => {
              setRestoreMsg("恢复中…");
              try {
                const r = await api3.restore(f);
                setDownside(r.settings.downside_anomaly);
                setWatch((await api3.watchlist()).items);
                setRestoreMsg("恢复成功");
              } catch (err) {
                setRestoreMsg(`恢复失败：${String(err)}`);
              }
            }} />
        )}
                <div className="muted">
          数据为免费非官方接口，仅供个人研究参考，不构成投资建议。
        </div>
      </Suspense></main>
    </>
  );
}
