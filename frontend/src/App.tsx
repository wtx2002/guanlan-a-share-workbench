import { useEffect, useState } from "react";
import { api, api2, api3, api4, api5, AnalysisCard, Anomaly, AnomalyStats, BacktestResult, Board, CapitalSignals, FinancialCheck, KbEntry, KBar, MinutePoint, NewsItem, Note, Overview, Pick, Picks, PriceAlert, Quote, ResearchReport, WatchItem } from "./api";
import { BreadthChart, EquityChart, KlineChart, SectorBarChart } from "./charts";
import { cls, heatColor, pct, yi } from "./lib/format";
import { CREDIBILITY_LABEL, KIND_LABEL, SOURCE_LABEL } from "./lib/labels";
import { usePoll } from "./hooks/usePoll";
import { BoardTable } from "./components/BoardTable";
import { ReportSections } from "./components/ReportSections";
import { BoardConstituentsPanel } from "./components/BoardConstituentsPanel";
import { WatchlistTable } from "./components/WatchlistTable";
import { PriceAlertsPanel } from "./components/PriceAlertsPanel";

export default function App() {
  const [tab, setTab] = useState("dashboard");
  const overview = usePoll(api.overview, 5000);
  const anomalies = usePoll(api.anomalies, 5000);
  const events = usePoll(api.events, 10000);
  const industry = usePoll(() => api.boards("industry"), 15000);
  const concept = usePoll(() => api.boards("concept"), 15000);
  const sources = usePoll(api.sources, 10000);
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
  const [sseLive, setSseLive] = useState(false);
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
  const ov: Overview | null = overview.data;

  // SSE realtime push (supplements polling; EventSource auto-reconnects)
  useEffect(() => {
    const es = new EventSource("/api/v1/stream");
    es.onopen = () => setSseLive(true);
    es.onerror = () => setSseLive(false);
    es.addEventListener("anomaly", (e) => {
      const a = JSON.parse((e as MessageEvent).data) as Anomaly;
      setLiveAnomalies((prev) => [a, ...prev].slice(0, 50));
    });
    es.addEventListener("news", (e) => {
      const n = JSON.parse((e as MessageEvent).data) as NewsItem;
      setLiveNews((prev) =>
        prev.some((x) => x.text === n.text) ? prev : [n, ...prev].slice(0, 50));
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
    return () => { es.close(); clearInterval(id); };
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
    setStock(found); setFinCheck(null); setFinError(""); setKline([]);
    api3.kline(found.symbol.slice(-6)).then((d) => setKline(d.bars))
      .catch(() => {});
    api2.financialCheck(found.symbol.slice(-6)).then(setFinCheck)
      .catch((e) => setFinError(String(e)));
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
      <header>
        <h1>观澜 · A股实时投研工作台</h1>
        <nav>
          {[["dashboard", "市场驾驶舱"], ["boards", "板块"],
            ["stock", "个股"], ["knowledge", "知识库"],
            ["analysis", "事件分析"], ["picks", "AI自动分析"],
            ["capital", "机构与主力信号"],
            ["notes", "研究笔记"],
            ["lab", "策略实验室"], ["sources", "数据源状态"]].map(([k, label]) => (
            <button key={k} className={tab === k ? "active" : ""}
              onClick={() => setTab(k)}>{label}</button>
          ))}
        </nav>
        <span className="muted">
          {ov?.collecting ? "采集中" : "非交易时段/未采集"} · 更新{" "}
          {ov?.updated_at ?? "-"} · SSE{sseLive ? "已连接" : "断开(轮询兜底)"}
        </span>
        <label className="muted" style={{ marginLeft: 12 }}>
          <input type="checkbox" checked={downside} onChange={async (e) => {
            const v = e.target.checked; setDownside(v);
            await api3.putSettings({ downside_anomaly: v }).catch(() => {});
          }} /> 下跌异动（默认关）
        </label>
      </header>
      <main>
        {overview.error && <div className="card">后端未连接：{overview.error}</div>}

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
            <WatchlistTable watch={watch} onRemove={async (symbol) => {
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
                  {[...liveAnomalies, ...(anomalies.data?.items ?? [])].slice(0, 50).map((a: Anomaly, i: number) => (
                    <tr key={i}>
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
                  <div className="muted" style={{ marginTop: 8 }}>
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
                {[...liveNews, ...(events.data?.items ?? [])].slice(0, 50).map((n: NewsItem, i: number) => (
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
            <button onClick={search} style={{ marginLeft: 8 }}>查询</button>
            {searchMsg && <div className="muted" style={{ marginTop: 8 }}>
              {searchMsg}</div>}
            {candidates.length > 1 && (
              <div style={{ marginTop: 8 }}>
                {candidates.map((c) => (
                  <button key={c.symbol} style={{ marginRight: 6, marginBottom: 6 }}
                    className={stock?.symbol === c.symbol ? "active" : ""}
                    onClick={() => openStock(c)}>
                    {c.name} {c.code}
                    <span className={cls(c.pct)}> {pct(c.pct)}</span>
                  </button>
                ))}
              </div>
            )}
            {stock && (
              <div style={{ marginTop: 16 }}>
                <div className="big">{stock.name}
                  <span className="muted"> {stock.symbol}</span></div>
                <div className={cls(stock.pct)} style={{ fontSize: 20 }}>
                  {stock.price.toFixed(2)} {pct(stock.pct)}</div>
                <button onClick={async () => {
                  await api3.addWatch(stock.symbol, stock.name);
                  setWatch((await api3.watchlist()).items);
                }}>加入自选</button>
                <button style={{ marginLeft: 8 }} onClick={() => {
                  setCard(null); setReport(null);
                  api4.analysisCard(stock.symbol).then(setCard)
                    .catch((e) => setSearchMsg(String(e)));
                }}>分析卡</button>
                <button style={{ marginLeft: 8 }} onClick={() => {
                  api4.researchReport(stock.symbol).then(setReport)
                    .catch((e) => setSearchMsg(String(e)));
                }}>规则研报</button>
                {card && (
                  <div style={{ marginTop: 12 }}>
                    <b>分析卡：综合分{card.score} · {card.verdict}</b>
                    <div className="muted">财报{card.sections.financial.status}
                      · 机构{card.sections.capital.status}
                      {card.sections.capital.institution_net_yi != null &&
                        ` 净额${card.sections.capital.institution_net_yi}亿`}
                    </div>
                    {card.sections.news.map((n, i) => (
                      <div className="news-item" key={i}>
                        <span className="tag">{n.label}</span>{n.text}
                      </div>))}
                    <div>风险：{card.risks.join("；")}</div>
                    {card.knowledge.related.map((k) => (
                      <div className="muted" key={k.id}>
                        📚 {k.title}：{k.core}</div>))}
                    {card.plain_summary && (
                      <div><b>大白话总结</b>：{card.plain_summary}</div>)}
                  </div>)}
                {report && (
                  <div style={{ marginTop: 12 }}>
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
                <h4 style={{ marginTop: 20 }}>财报核查
                  {finCheck && <span className="muted">
                    {" "}· {finCheck.report_period}（披露 {finCheck.notice_date}）
                  </span>}</h4>
                {finError && <div className="muted">
                  财报数据源失败，未编造数据：{finError}</div>}
                {!finCheck && !finError &&
                  <div className="muted">财报核查加载中…</div>}
                {finCheck && (
                  <>
                    <table><tbody>
                      {finCheck.checks.map((c) => (
                        <tr key={c.name}>
                          <td>{c.name}</td>
                          <td className={c.label === "健康" ? "up"
                            : c.label === "异常" ? "down" : ""}>
                            <b>{c.label}</b></td>
                          <td>{c.detail}
                            <span className="muted"> [{c.kb}]</span></td>
                        </tr>
                      ))}
                    </tbody></table>
                    <div className="muted" style={{ marginTop: 8 }}>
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
          <section className="card">
            <h3>交易知识库（110条 · 书籍 / 大鳄 / A股专题 / 风控 / 行为金融 / 人性群体 / 交易心理 / 金融基础 / 财报估值 / 宏观政策 / 制度事件 / 行业框架 / 回测陷阱）</h3>
            <div>
              <button className={kbCat === "" ? "active" : ""}
                onClick={() => setKbCat("")}>全部</button>
              {Object.entries(kbCats).map(([k, v]) => (
                <button key={k} className={kbCat === k ? "active" : ""}
                  onClick={() => setKbCat(k)} style={{ marginLeft: 6 }}>{v}</button>
              ))}
              <input value={kbQ} onChange={(e) => setKbQ(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" &&
                  api2.knowledge(kbCat, kbQ).then((d) => setKbItems(d.items))}
                placeholder="搜索关键词后回车" style={{ marginLeft: 10 }} />
            </div>
            {kbItems.map((e) => (
              <div className="news-item" key={e.id}>
                <b>{e.title}</b>
                <span className="muted"> · {e.subject}</span>
                <div>{e.core}</div>
                <ul>{e.rules.map((r, i) => <li key={i}>{r}</li>)}</ul>
                <div className="muted">适用：{e.scenarios}</div>
                <div className="muted">误区：{e.pitfalls}</div>
                <div className="muted">与本系统信号：{e.system_mapping}</div>
                <div>{e.tags.map((t) => <span className="tag" key={t}>{t}</span>)}</div>
              </div>
            ))}
          </section>
        )}

        {tab === "analysis" && (
          <section className="two-col">
            <div className="card">
              <h3>新闻事件分析（自动标签 + 关联知识）</h3>
              {(analysis?.news ?? []).map((n, i) => (
                <div className="news-item" key={i}>
                  <span className="muted">{n.time} · {SOURCE_LABEL[n.source] ?? n.source}</span>
                  {n.credibility && <span className={`cred cred-${n.credibility}`}>
                    {CREDIBILITY_LABEL[n.credibility] ?? n.credibility}</span>}
                  <div>{n.text}</div>
                  <div>{n.tags.map((t) => <span className="tag" key={t}>{t}</span>)}</div>
                  {n.related_knowledge.map((k) => (
                    <div className="muted" key={k.id}>📚 {k.title}：{k.core}</div>
                  ))}
                </div>
              ))}
              {!(analysis?.news.length) && <div className="muted">暂无新闻事件</div>}
            </div>
            <div className="card">
              <h3>异动事件分析</h3>
              {(analysis?.anomalies ?? []).map((a, i) => (
                <div className="news-item" key={i}>
                  <span className="tag">{KIND_LABEL[a.kind] ?? a.kind}</span>
                  {a.name} <span className="muted">{a.code}</span>
                  <span className="up"> {pct(a.pct)}</span>
                  <div>{(a.tags ?? []).map((t) =>
                    <span className="tag" key={t}>{t}</span>)}</div>
                  {(a.related_knowledge ?? []).map((k) => (
                    <div className="muted" key={k.id}>📚 {k.title}：{k.core}</div>
                  ))}
                </div>
              ))}
              {!(analysis?.anomalies.length) && <div className="muted">暂无异动事件</div>}
            </div>
          </section>
        )}

        {tab === "picks" && (
          <>
            <section className="card">
              <h3>AI自动分析（知识库规则驱动 · 透明评分）</h3>
              <div className="muted">
                {picks
                  ? `全市场 ${picks.stock_count} 只评分 · 更新 ${picks.updated_at}` +
                    (picks.stale ? " · 数据源暂时失败，显示缓存" : "")
                  : "正在抓取全市场数据评分…"}
              </div>
              {picks && <div className="muted">{picks.model}</div>}
              {picks && (["news", "institution"] as const).map((part) => {
                const st = picks.source_status?.[part];
                if (!st) return null;
                const label = part === "news" ? "新闻催化" : "机构动向";
                const errs = Object.entries(st.errors ?? {});
                if (!st.ok)
                  return <div className="down" key={part}>
                    {label}数据源缺失，该部分计0分
                    {errs.length ? `（${errs.map(([k, v]) => `${k}: ${v}`).join("；")}）` : ""}
                  </div>;
                return errs.length ? (
                  <div className="muted" key={part}>
                    {label}部分源失败：{errs.map(([k]) => k).join("、")}
                    {part === "institution" && st.trade_date
                      ? ` · 龙虎榜交易日 ${st.trade_date}` : ""}
                  </div>) : (
                  <div className="muted" key={part}>
                    {label}已融合
                    {part === "news" && st.count != null
                      ? `（近24h新闻池 ${st.count} 条）` : ""}
                    {part === "institution" && st.trade_date
                      ? `（龙虎榜交易日 ${st.trade_date}，盘后披露）` : ""}
                  </div>);
              })}
              {picksError && <div className="down">{picksError}</div>}
              <button style={{ marginTop: 8 }} onClick={() => {
                setPicksError("");
                api2.picks(true).then(setPicks)
                  .catch((e) => setPicksError(String(e)));
              }}>重新分析</button>
              <button style={{ marginTop: 8, marginLeft: 8 }} onClick={() => {
                api4.picksDaily().then((d) => setBulletin(d.text))
                  .catch((e) => setPicksError(String(e)));
              }}>存当日榜单并生成播报</button>
              {bulletin && <pre style={{ whiteSpace: "pre-wrap",
                marginTop: 10 }}>{bulletin}</pre>}
              {picks && (
                <div style={{ marginTop: 10 }}>
                  {(["industry", "concept"] as const).map((kind) => (
                    <div key={kind} className="muted">
                      {kind === "industry" ? "强势行业" : "强势概念"}：
                      {picks.sector_strength[kind].map((s) => (
                        <span className="tag" key={s.name}>
                          {s.name} {pct(s.pct)} · 龙头{s.leader}
                        </span>))}
                    </div>
                  ))}
                </div>
              )}
            </section>
            <section className="two-col">
              {([["短线潜力榜 Top15（动量/量价/梯队）", picks?.short ?? []],
                 ["长线潜力榜 Top15（规模/估值/安全边际）", picks?.long ?? []]
                ] as [string, Pick[]][]).map(([title, items]) => (
                <div className="card" key={title}>
                  <h3>{title}</h3>
                  {items.map((p, i) => (
                    <div className="news-item" key={p.symbol}>
                      <b>{i + 1}. {p.name}</b>
                      <span className="muted"> {p.code}</span>
                      <span className={cls(p.pct)}> {pct(p.pct)}</span>
                      <span className="muted"> 价{p.price.toFixed(2)} ·
                        成交{yi(p.amount)} · 换手{p.turnover}% ·
                        PE{p.per} · PB{p.pb} · 市值{p.mktcap_yi}亿</span>
                      <span className="tag">总分{p.score}</span>
                      <div>
                        {([["行情", p.breakdown.market],
                           ["新闻催化", p.breakdown.news],
                           ["机构动向", p.breakdown.institution],
                           ["量价信号", p.breakdown.volume]] as const)
                          .map(([label, part]) => (
                            <span className="tag" key={label}>
                              {label}{part.missing ? "缺失" :
                                `${part.score >= 0 ? "+" : ""}${part.score}`}
                            </span>))}
                      </div>
                      {p.breakdown.news.evidence.map((e, j) => (
                        <div className="muted" key={`n${j}`}>
                          📰 [{e.label}·{CREDIBILITY_LABEL[e.credibility ?? ""] ?? e.credibility}
                          {e.points != null ? ` ${e.points >= 0 ? "+" : ""}${e.points}分` : ""}]
                          {e.title}
                        </div>))}
                      {p.breakdown.institution.evidence.map((e, j) => (
                        <div className="muted" key={`i${j}`}>
                          🏦 {e.kind === "institution"
                            ? `机构席位净${(e.net_yi ?? 0) >= 0 ? "买" : "卖"}${Math.abs(e.net_yi ?? 0)}亿（${e.seats}席）`
                            : e.kind === "connect"
                              ? `股通席位净${(e.net_yi ?? 0) >= 0 ? "买" : "卖"}${Math.abs(e.net_yi ?? 0)}亿`
                              : `大宗折价${e.discount_pct}%（${e.amount_yi}亿）`}
                          {e.points != null ? ` ${e.points >= 0 ? "+" : ""}${e.points}分` : ""}
                          {e.trade_date ? ` · ${e.trade_date}` : ""}
                        </div>))}
                      {p.breakdown.volume.evidence.map((e, j) => (
                        <div className="muted" key={`v${j}`}>
                          📊 {e.signal}：{e.reason}
                          {e.points != null ? ` ${e.points >= 0 ? "+" : ""}${e.points}分` : ""}
                        </div>))}
                      <div>{p.reasons.map((r) =>
                        <span className="tag" key={r}>{r}</span>)}</div>
                      {p.risks.map((r) => (
                        <div className="muted" key={r}>⚠ {r}</div>))}
                      {p.knowledge.map((k) => (
                        <div className="muted" key={k.id}>
                          📚 {k.title}：{k.core}</div>))}
                    </div>
                  ))}
                  {!items.length && <div className="muted">暂无数据</div>}
                </div>
              ))}
            </section>
            {picks && <div className="muted">{picks.disclaimer}</div>}
          </>
        )}

        {tab === "capital" && (
          <>
            <section className="card">
              <h3>机构与主力信号（龙虎榜盘后 · 量价推断）</h3>
              <div className="muted">
                {capital
                  ? `龙虎榜交易日 ${capital.trade_date} · 更新 ${capital.updated_at}` +
                    (capital.stale ? " · 数据源暂时失败，显示缓存" : "")
                  : "正在抓取龙虎榜/大宗/北向与全市场快照…"}
              </div>
              {capitalError && <div className="down">{capitalError}</div>}
              {capital && Object.entries(capital.errors).map(([k, v]) => (
                <div className="down" key={k}>{k} 数据源失败：{v}</div>))}
              <button style={{ marginTop: 8 }} onClick={() => {
                setCapitalError("");
                api2.capital(true).then(setCapital)
                  .catch((e) => setCapitalError(String(e)));
              }}>重新抓取</button>
              {capital && (
                <div className="muted" style={{ marginTop: 10 }}>
                  北向资金：{capital.northbound.note}
                  {(["s2n", "n2s"] as const).map((k) => {
                    const v = capital.northbound[k];
                    return typeof v === "object" ? (
                      <div key={k}>{v.label} {v.date} · {v.points} 个点 ·
                        末值原始序列 {v.last_raw || "-"}</div>) : null;
                  })}
                </div>
              )}
            </section>
            <section className="two-col">
              {([["机构净买榜（龙虎榜机构席位）", capital?.institution_net_buy ?? []],
                 ["机构净卖榜（龙虎榜机构席位）", capital?.institution_net_sell ?? []]
                ] as const).map(([title, items]) => (
                <div className="card" key={title}>
                  <h3>{title}</h3>
                  <table><thead><tr><th>股票</th><th>机构净额</th>
                    <th>买/卖</th><th>席位</th><th>当日涨跌</th></tr></thead>
                    <tbody>
                      {items.map((r) => (
                        <tr key={r.code}>
                          <td>{r.name || "-"} <span className="muted">{r.code}</span></td>
                          <td className={cls(r.net_yi)}>{r.net_yi}亿</td>
                          <td className="muted">{r.buy_yi}/{r.sell_yi}亿</td>
                          <td>{r.seats}</td>
                          <td className={cls(r.change_rate)}>{pct(r.change_rate)}</td>
                        </tr>))}
                    </tbody></table>
                  {!items.length && <div className="muted">暂无数据</div>}
                </div>
              ))}
            </section>
            <section className="card">
              <h3>大宗交易折价榜（折价率大在前）</h3>
              <table><thead><tr><th>股票</th><th>成交价/收盘价</th>
                <th>折价率</th><th>金额</th><th>买方</th><th>卖方</th></tr></thead>
                <tbody>
                  {(capital?.block_trade_discounts ?? []).map((r, i) => (
                    <tr key={i}>
                      <td>{r.name} <span className="muted">{r.code}</span></td>
                      <td>{r.deal_price}/{r.close_price}</td>
                      <td className={cls(-r.discount_pct)}>-{r.discount_pct}%</td>
                      <td>{r.amount_yi}亿</td>
                      <td className="muted">{r.buyer}</td>
                      <td className="muted">{r.seller}</td>
                    </tr>))}
                </tbody></table>
              {!capital?.block_trade_discounts.length &&
                <div className="muted">暂无数据</div>}
            </section>
            <section className="two-col">
              {([["主力进场信号（量价推断）", capital?.volume_signals.main_entry ?? []],
                 ["低吸信号（量价推断）", capital?.volume_signals.dip_buy ?? []],
                 ["主力撤离信号（量价推断）", capital?.volume_signals.main_exit ?? []]
                ] as const).map(([title, items]) => (
                <div className="card" key={title}>
                  <h3>{title}</h3>
                  {items.map((r) => (
                    <div className="news-item" key={r.code}>
                      <b>{r.name}</b>
                      <span className="muted"> {r.code}</span>
                      <span className={cls(r.pct)}> {pct(r.pct)}</span>
                      <span className="muted"> 价{r.price.toFixed(2)} ·
                        成交{r.amount_yi}亿</span>
                      <div className="muted">{r.reason}</div>
                    </div>))}
                  {!items.length && <div className="muted">暂无信号</div>}
                </div>
              ))}
            </section>
            {capital && <div className="muted">{capital.disclaimer}</div>}
          </>
        )}

        {tab === "notes" && (
          <section className="card">
            <h3>研究笔记（本地保存）</h3>
            <input value={noteTitle} onChange={(e) => setNoteTitle(e.target.value)}
              placeholder="标题" style={{ width: "100%", marginBottom: 8 }} />
            <textarea value={noteBody} onChange={(e) => setNoteBody(e.target.value)}
              placeholder="记录计划、证伪条件、复盘……" rows={4}
              style={{ width: "100%", background: "var(--card)", color: "var(--text)",
                border: "1px solid var(--border)", borderRadius: 6, padding: 8 }} />
            <button style={{ marginTop: 8 }} onClick={async () => {
              await api2.addNote(noteTitle, noteBody, []);
              setNoteTitle(""); setNoteBody("");
              setNotes((await api2.notes()).items);
            }}>保存笔记</button>
            {notes.map((n) => (
              <div className="news-item" key={n.id}>
                <b>{n.title}</b>
                <span className="muted"> {new Date(n.ts * 1000).toLocaleString()}</span>
                <button style={{ marginLeft: 8 }} onClick={async () => {
                  await api2.deleteNote(n.id);
                  setNotes((await api2.notes()).items);
                }}>删除</button>
                <div style={{ whiteSpace: "pre-wrap" }}>{n.body}</div>
              </div>
            ))}
          </section>
        )}

        {tab === "lab" && (
          <section className="card">
            <h3>策略实验室（日K回测 · 不自动下单）</h3>
            <input value={btSymbol} onChange={(e) => setBtSymbol(e.target.value)}
              placeholder="股票代码，如 600519" />
            <select value={btStrategy} onChange={(e) => setBtStrategy(e.target.value)}
              style={{ marginLeft: 8, background: "var(--card)", color: "var(--text)",
                border: "1px solid var(--border)", borderRadius: 6, padding: 8 }}>
              {btStrategies.map((s) =>
                <option key={s.id} value={s.id}>{s.label}</option>)}
            </select>
            <button onClick={runBacktest} style={{ marginLeft: 8 }}>运行回测</button>
            {btError && <div className="down">{btError}</div>}
            {btResult && (
              <div style={{ marginTop: 14 }}>
                <div className="muted">{btResult.symbol} · {btResult.start} 至
                  {btResult.end} · {btResult.bars} 根日K · 数据源 {btResult.source}</div>
                <table><tbody><tr>
                  <td>交易次数</td><td>{btResult.trades}</td>
                  <td>胜率</td><td>{btResult.win_rate}%</td>
                  <td>总收益</td><td className={cls(btResult.total_return_pct)}>
                    {pct(btResult.total_return_pct)}</td>
                  <td>最大回撤</td><td className="down">
                    {pct(btResult.max_drawdown_pct)}</td>
                  <td>夏普</td><td>{btResult.sharpe}</td>
                </tr></tbody></table>
                <EquityChart curve={btResult.equity_curve} />
                <table><thead><tr><th>买入</th><th>价格</th><th>卖出</th>
                  <th>价格</th><th>收益</th></tr></thead><tbody>
                  {btResult.trade_list.map((t, i) => (
                    <tr key={i}><td>{t.date}</td><td>{t.price}</td>
                      <td>{t.exit_date}</td><td>{t.exit_price}</td>
                      <td className={cls(t.return_pct)}>{pct(t.return_pct)}</td></tr>
                  ))}
                </tbody></table>
                <div className="muted">{btResult.disclaimer}</div>
              </div>
            )}
          </section>
        )}

        {tab === "sources" && (
          <section className="card">
            <h3>数据源状态</h3>
            <div className="muted">
              行情更新 {sources.data?.market_updated_at ?? "-"} ·
              新闻更新 {sources.data?.news_updated_at ?? "-"} ·
              {sources.data?.collecting ? "采集中" : "未采集（非交易时段）"}
            </div>
            <pre>{JSON.stringify(sources.data?.items ?? [], null, 2)}</pre>
            <h3 style={{ marginTop: 16 }}>在线备份 / 恢复</h3>
            <div className="muted">
              备份为 SQLite 在线备份文件（含笔记/设置/自选/事件）；
              恢复会校验文件完整性与表结构，校验不过不执行。
            </div>
            <div style={{ marginTop: 8 }}>
              <a href="/api/v1/system/backup">
                <button>下载备份</button></a>
              <label style={{ marginLeft: 12 }}>
                恢复备份：
                <input type="file" accept=".db" onChange={async (e) => {
                  const f = e.target.files?.[0];
                  if (!f) return;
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
              </label>
              {restoreMsg && <span className="muted" style={{ marginLeft: 8 }}>
                {restoreMsg}</span>}
            </div>
          </section>
        )}
        <div className="muted">
          数据为免费非官方接口，仅供个人研究参考，不构成投资建议。
        </div>
      </main>
    </>
  );
}
