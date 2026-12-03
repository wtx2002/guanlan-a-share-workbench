import { Suspense, lazy, useEffect, useRef, useState, type ComponentType } from "react";
import { api, api2, api3, api4, api5, AnalysisCard, Anomaly, AnomalyStats, BacktestResult, Board, CapitalSignals, FinancialCheck, KbEntry, KBar, MinutePoint, NewsItem, Note, Overview, Pick, Picks, PriceAlert, Quote, ResearchReport, WatchItem } from "./api";
import { cls, heatColor, pct, yi } from "./lib/format";
import { CREDIBILITY_LABEL, KIND_LABEL, SOURCE_LABEL } from "./lib/labels";
import { usePoll } from "./hooks/usePoll";
import { BoardTable } from "./components/BoardTable";
import { ReportSections } from "./components/ReportSections";
import { BoardConstituentsPanel } from "./components/BoardConstituentsPanel";
import { WatchlistTable } from "./components/WatchlistTable";
import { PriceAlertsPanel } from "./components/PriceAlertsPanel";
import { Header } from "./components/Header";
import { useHashRoute } from "./lib/useHashRoute";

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
const BreadthChart = lazyPage(() => import("./charts"), "BreadthChart");
const SectorBarChart = lazyPage(() => import("./charts"), "SectorBarChart");
const KlineChart = lazyPage(() => import("./charts"), "KlineChart");

export default function App() {
  const [tab, setTab] = useHashRoute();
  const [sseLive, setSseLive] = useState(false);
  // SSE live -> poll slowly as fallback only; SSE down -> fast poll.
  const overview = usePoll(api.overview, sseLive ? 30000 : 5000);
  const anomalies = usePoll(api.anomalies, sseLive ? 30000 : 5000);
  const events = usePoll(api.events, sseLive ? 60000 : 10000);
  const industry = usePoll(() => api.boards("industry"), 15000);
  const concept = usePoll(() => api.boards("concept"), 15000);
  const sources = usePoll(api.sources, sseLive ? 60000 : 10000);
  const [kbCat, setKbCat] = useState("");
  const [kbQ, setKbQ] = useState("");
  const [kbItems, setKbItems] = useState<KbEntry[]>([]);
  const [kbCats, setKbCats] = useState<Record<string, string>>({});
  const [analysis, setAnalysis] = useState<Awaited<ReturnType<typeof api2.analysis>> | null>(null);
  const [notes, setNotes] = useState<Note[]>([]);
  const [noteTitle, setNoteTitle] = useState("");
  const [noteBody, setNoteBody] = useState("");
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
    const id = setInterval(() => {
      api3.history().then((d) => setHistory(d.items)).catch(() => {});
    }, 60000);
    const watchId = setInterval(() => {
      api3.watchlist().then((d) => setWatch(d.items)).catch(() => {});
    }, 15000);
    return () => { es.close(); clearInterval(id); clearInterval(watchId); };
  }, []);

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
    setCard(null); setReport(null);
    api3.kline(found.symbol.slice(-6))
      .then((d) => { if (stockReq.current === req) setKline(d.bars); })
      .catch(() => {});
    api2.financialCheck(found.symbol.slice(-6))
      .then((d) => { if (stockReq.current === req) setFinCheck(d); })
      .catch((e) => { if (stockReq.current === req) setFinError(String(e)); });
  }

  async function openByCode(code: string) {
    try {
      const r = await api.quotes(code);
      const hit = r.items.find((q) => q.code === code) ?? r.items[0];
      if (hit) { openStock(hit); setTab("stock"); }
    } catch { /* keep current page on lookup failure */ }
  }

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
    } catch (e) {
      setSearchMsg(`搜索失败：${String(e)}`);
    }
  }

  return (
    <>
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
          </div>
        )}
        {tab === "dashboard" && ov && ov.stock_count > 0 && (
          <>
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
            </section>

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
                  {[...liveAnomalies, ...(anomalies.data?.items ?? [])]
                    .filter((a, i, arr) => arr.findIndex(
                      (x) => x.code === a.code && x.kind === a.kind
                        && x.ts === a.ts) === i)
                    .slice(0, 50).map((a: Anomaly, i: number) => (
                    <tr key={i} onClick={() => a.code && openByCode(a.code)}
                      style={a.code ? { cursor: "pointer" } : undefined}>
                      <td><span className="tag">{KIND_LABEL[a.kind] ?? a.kind}</span>
                        {a.name} <span className="muted">{a.code}</span></td>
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
                {[...liveNews, ...(events.data?.items ?? [])]
                  .filter((n, i, arr) => arr.findIndex(
                    (x) => (x.hash ?? `${x.time}|${x.text}`)
                      === (n.hash ?? `${n.time}|${n.text}`)) === i)
                  .slice(0, 50).map((n: NewsItem, i: number) => (
                  <div className="news-item" key={i}>
                    <span className="muted">{n.time} · {SOURCE_LABEL[n.source] ?? n.source} · 分{n.score}</span>
                    {n.credibility && (
                      <span className={`cred cred-${n.credibility}`}>
                        {CREDIBILITY_LABEL[n.credibility] ?? n.credibility}
                      </span>)}
                    <div>{n.text}</div>
                    <div>{n.keywords.map((k) =>
                      <span className="tag" key={k}>{k}</span>)}</div>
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
            onOpenStock={(q) => { setTab("stock"); openStock(q); }} />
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
                    onClick={() => openStock(c)}>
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
                <button className="ml-8" onClick={() => {
                  setCard(null); setReport(null);
                  const req = stockReq.current;
                  api4.analysisCard(stock.symbol)
                    .then((d) => { if (stockReq.current === req) setCard(d); })
                    .catch((e) => setSearchMsg(String(e)));
                }}>分析卡</button>
                <button className="ml-8" onClick={() => {
                  const req = stockReq.current;
                  api4.researchReport(stock.symbol)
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
                  </div>)}
                {report && (
                  <div className="mt-12">
                    <b>研报（{report.engine_note}）</b>
                    <ReportSections report={report} />
                    <div className="muted">{report.disclaimer}</div>
                  </div>)}
                <KlineChart bars={kline} name={stock.name} />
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
              </div>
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
          <NotesPage notes={notes} title={noteTitle}
            setTitle={setNoteTitle} body={noteBody} setBody={setNoteBody}
            onSave={async () => {
              await api2.addNote(noteTitle, noteBody, []);
              setNoteTitle(""); setNoteBody("");
              setNotes((await api2.notes()).items);
            }}
            onDelete={async (id: number) => {
              await api2.deleteNote(id);
              setNotes((await api2.notes()).items);
            }} />
        )}

        
        {tab === "lab" && (
          <LabPage symbol={btSymbol} setSymbol={setBtSymbol}
            strategy={btStrategy} setStrategy={setBtStrategy}
            strategies={btStrategies} onRun={runBacktest}
            error={btError} result={btResult} />
        )}

        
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
