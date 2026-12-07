import { useCallback, useEffect, useState } from "react";
import { api7, api8, type AuctionReport, type AuctionRow, type Calibration,
  type AnnouncementPdfReport, type SentimentHistory,
  type PositionsReport } from "../api";

const num = (v: number | null | undefined, digits = 2) =>
  v == null ? "无数据" : v.toFixed(digits);

/** 1) Trading-discipline engine: manual positions only. */
export function PositionsPage() {
  const [report, setReport] = useState<PositionsReport | null>(null);
  const [msg, setMsg] = useState("");
  const [form, setForm] = useState({ code: "", shares: "", cost: "",
    stop_loss: "", total_assets: "", industry: "",
    take_profit_pct: "", trailing_activate_pct: "",
    trailing_drawdown_pct: "", plan_reason: "", plan_source: "" });
  const load = useCallback(() => {
    api7.positions().then(setReport)
      .catch((e) => setMsg(`持仓加载失败：${String(e)}`));
  }, []);
  useEffect(load, [load]);
  const set = (k: string, v: string) =>
    setForm((f) => ({ ...f, [k]: v }));
  const submit = async () => {
    try {
      const body: Record<string, unknown> = {
        code: form.code, shares: Number(form.shares),
        cost: Number(form.cost) };
      if (form.stop_loss) body.stop_loss = Number(form.stop_loss);
      if (form.total_assets) {
        body.total_assets = Number(form.total_assets);
      }
      for (const k of ["take_profit_pct", "trailing_activate_pct",
                       "trailing_drawdown_pct"] as const) {
        if (form[k]) body[k] = Number(form[k]);
      }
      for (const k of ["industry", "plan_reason", "plan_source"] as const) {
        if (form[k]) body[k] = form[k];
      }
      setReport(await api7.addPosition(body));
      setMsg("已录入（手动记录，不连接真实账户）");
    } catch (e) { setMsg(`录入失败：${String(e)}`); }
  };
  return (
    <section className="card">
      <h3>持仓纪律引擎</h3>
      <div className="muted">
        手动录入持仓与总资产；单票&gt;30%警告、&gt;50%强警告、
        破止损线/浮亏&gt;7%提醒（配 webhook 时推送）。
        只提醒不下单。
      </div>
      {msg && <div className="mt-8">{msg}</div>}
      <div className="mt-8">
        <input placeholder="代码如000525" value={form.code}
          onChange={(e) => set("code", e.target.value)} />
        <input placeholder="股数" value={form.shares}
          onChange={(e) => set("shares", e.target.value)} />
        <input placeholder="成本价" value={form.cost}
          onChange={(e) => set("cost", e.target.value)} />
        <input placeholder="止损线(可选)" value={form.stop_loss}
          onChange={(e) => set("stop_loss", e.target.value)} />
        <input placeholder="总资产(元)" value={form.total_assets}
          onChange={(e) => set("total_assets", e.target.value)} />
        <input placeholder="行业(可选)" value={form.industry}
          onChange={(e) => set("industry", e.target.value)} />
        <input placeholder="止盈%(可选)" value={form.take_profit_pct}
          onChange={(e) => set("take_profit_pct", e.target.value)} />
        <input placeholder="移动锁利激活%(可选)"
          value={form.trailing_activate_pct}
          onChange={(e) => set("trailing_activate_pct", e.target.value)} />
        <input placeholder="移动锁利回撤%(可选)"
          value={form.trailing_drawdown_pct}
          onChange={(e) => set("trailing_drawdown_pct", e.target.value)} />
        <input placeholder="买入计划理由(可选)" value={form.plan_reason}
          onChange={(e) => set("plan_reason", e.target.value)} />
        <input placeholder="计划来源如长线榜(可选)" value={form.plan_source}
          onChange={(e) => set("plan_source", e.target.value)} />
        <button onClick={submit}>录入持仓</button>
        <button className="ml-8" onClick={load}>刷新</button>
      </div>
      {report && (
        <>
          <div className="mt-8">
            总资产 {report.total_assets_missing ? "未录入（仓位占比无数据）"
              : `${num(report.total_assets)}元`}
            {" · "}持仓市值 {num(report.market_value_total)}元
            {" · "}总仓位 {num(report.position_weight_pct, 1)}%
          </div>
          {report.sentiment_cap && (
            <div className="muted">
              情绪总仓位上限：{report.sentiment_cap.cap_pct == null
                ? "无数据" : `${report.sentiment_cap.cap_pct}%`}
              （{report.sentiment_cap.note}）
            </div>)}
          {(report.industry_concentration ?? []).map((r) => (
            <span key={r.industry} className="tag">
              {r.industry} 占持仓{num(r.share_of_holdings_pct, 1)}%
              {r.warn ? "（集中度警告）" : ""}
            </span>))}
          {report.alerts.map((a, i) => (
            <div key={i} className="down">
              {a.name}({a.code}) {a.text}
            </div>))}
          <table><thead><tr><th>股票</th><th>股数/成本</th>
            <th>现价</th><th>市值</th><th>仓位</th><th>浮盈亏</th>
            <th>距止损</th><th>操作</th></tr></thead>
            <tbody>
              {report.items.map((p) => (
                <tr key={p.id}>
                  <td>{p.name}({p.code})</td>
                  <td>{p.shares} / {num(p.cost)}</td>
                  <td>{p.quote_missing ? "无行情" : num(p.price)}</td>
                  <td>{num(p.market_value)}</td>
                  <td>{num(p.weight_pct, 1)}%</td>
                  <td className={(p.pnl ?? 0) >= 0 ? "up" : "down"}>
                    {num(p.pnl)} ({num(p.pnl_pct, 1)}%)</td>
                  <td>{num(p.stop_distance_pct, 1)}%</td>
                  <td>
                    <button onClick={() => {
                      const price = window.prompt("平仓价格");
                      if (!price) return;
                      const reason = window.prompt(
                        "平仓原因（如止盈/止损/移动锁利/计划失效）") ?? "";
                      api8.closePosition(p.id, {
                        close_price: Number(price),
                        close_reason: reason }).then(setReport)
                        .catch((e) => setMsg(String(e)));
                    }}>平仓</button>
                    <button className="ml-8" onClick={() =>
                      api7.deletePosition(p.id).then(setReport)
                        .catch((e) => setMsg(String(e)))}>删除</button>
                  </td>
                </tr>))}
            </tbody></table>
          {!report.items.length &&
            <div className="muted">暂无持仓记录</div>}
          {report.attribution && (
            <div className="muted">
              平仓归因：已平仓{report.attribution.closed_count}笔 ·
              {report.attribution.note}
              {(report.attribution.by_close_reason ?? []).map((g) => (
                <span key={g.group} className="tag">
                  {g.group} {g.count}笔 胜率{g.win_rate_pct}%
                  均{g.avg_realized_pct}%（{g.status}）
                </span>))}
            </div>)}
          <div className="muted">{report.disclaimer}</div>
        </>)}
    </section>
  );
}

/** 2) Pick win-rate self-calibration by signal dimension. */
export function CalibrationPage() {
  const [data, setData] = useState<Calibration | null>(null);
  const [msg, setMsg] = useState("");
  useEffect(() => {
    api7.calibration().then(setData)
      .catch((e) => setMsg(`校准加载失败：${String(e)}`));
  }, []);
  return (
    <section className="card">
      <h3>选股胜率自校准</h3>
      <div className="muted">
        连续维度按样本33/66分位数三分位，量价按进场/低吸/中性/撤离
        类别分桶；统计1/5/20日胜率与超额。权重建议仅供参考，
        不自动调整。样本不足明示。
      </div>
      {msg && <div className="down">{msg}</div>}
      {data && (
        <>
          <div className="mt-8">
            样本期 {data.dates[0] ?? "-"} 至{" "}
            {data.dates[data.dates.length - 1] ?? "-"} ·{" "}
            {data.cohorts}个选股日 · 状态 {data.status}
          </div>
          {data.suggestions.map((s, i) => (
            <div key={i} className="mt-8">{s.text}</div>))}
          {data.sample_progress && (
            <div className="muted mt-8">
              样本进度 {data.sample_progress.cohort_days}/
              {data.sample_progress.target_days}个交易日
              （还差{data.sample_progress.remaining_days}日；
              {data.sample_progress.note}）
            </div>)}
          {!data.suggestions.length && (
            <div className="muted mt-8">
              暂无权重调整建议（样本不足或分段差异不显著）
            </div>)}
          <div className="muted">{data.bucket_rule}</div>
          {data.discipline_attribution && (
            <div className="muted">
              纪律平仓归因衔接：已平仓
              {data.discipline_attribution.closed_count}笔 ·
              {data.discipline_attribution.note}
            </div>)}
          <table><thead><tr><th>维度</th><th>期限</th>
            <th>分桶 胜率/超额(n)</th></tr></thead>
            <tbody>
              {Object.entries(data.dimensions).flatMap(([dim, d]) =>
                Object.entries(d.horizons).map(([h, buckets]) => (
                  <tr key={`${dim}-${h}`}>
                    <td>{d.label}
                      {d.thresholds
                        ? `（33分位${d.thresholds.p33} / 66分位${d.thresholds.p66}）`
                        : ""}
                      {d.missing_count
                        ? ` 缺失${d.missing_count}` : ""}</td>
                    <td>{h}日</td>
                    <td>{Object.entries(buckets).map(([b, v]) => (
                      <span key={b} className="tag">
                        {d.bucket_labels?.[b] ?? b}：
                        {v.count
                          ? `${num(v.win_rate_pct, 1)}% / ` +
                            `${num(v.avg_relative_return_pct)}pp (${v.count})`
                          : "无样本"}
                      </span>))}</td>
                  </tr>)))}
            </tbody></table>
          {data.limitations.map((t, i) => (
            <div key={i} className="muted">{t}</div>))}
        </>)}
    </section>
  );
}

function AuctionTable({ title, rows }: { title: string;
  rows: AuctionRow[] }) {
  return (
    <>
      <h4>{title}</h4>
      <table><thead><tr><th>股票</th><th>竞价价</th><th>竞价涨幅</th>
        <th>竞价金额</th><th>量占昨量</th></tr></thead>
        <tbody>
          {rows.slice(0, 20).map((r) => (
            <tr key={r.code}><td>{r.name}({r.code})</td>
              <td>{num(r.auction_price)}</td>
              <td className={r.auction_pct >= 0 ? "up" : "down"}>
                {num(r.auction_pct)}%</td>
              <td>{num(r.auction_amount / 1e8)}亿</td>
              <td>{num(r.volume_ratio_pct)}%</td></tr>))}
        </tbody></table>
      {!rows.length && <div className="muted">暂无数据</div>}
    </>
  );
}

/** 3) Pre-open auction analysis (labelled non-official source). */
export function AuctionPage() {
  const [data, setData] = useState<AuctionReport | null>(null);
  const [msg, setMsg] = useState("");
  useEffect(() => {
    api7.auction().then(setData)
      .catch((e) => setMsg(`竞价加载失败：${String(e)}`));
  }, []);
  return (
    <section className="card">
      <h3>竞价分析（09:15-09:30）</h3>
      {msg && <div className="down">{msg}</div>}
      {data && (
        <>
          <div className="muted">
            {data.date ?? ""} {data.captured_at ?? ""} ·{" "}
            {data.phase ?? ""} · 覆盖{data.stock_count}只
            {data.degraded ? " · 已降级" : ""}
          </div>
          <div className="muted">{data.basis}</div>
          <AuctionTable title="自选竞价" rows={data.watchlist} />
          <AuctionTable title="竞价涨幅榜" rows={data.top_pct} />
          <AuctionTable title="竞价金额榜" rows={data.top_amount} />
          <AuctionTable title="竞价量占昨量榜"
            rows={data.top_volume_ratio} />
        </>)}
    </section>
  );
}

/** 4) Sentiment temperature history. */
export function SentimentPage() {
  const [data, setData] = useState<SentimentHistory | null>(null);
  const [msg, setMsg] = useState("");
  useEffect(() => {
    api7.sentiment().then(setData)
      .catch((e) => setMsg(`情绪加载失败：${String(e)}`));
  }, []);
  const items = data?.items ?? [];
  const points = items.map((d, i) =>
    `${items.length > 1 ? (i / (items.length - 1)) * 560 : 0},` +
    `${110 - d.temperature}`).join(" ");
  const last = items[items.length - 1];
  return (
    <section className="card">
      <h3>情绪温度历史</h3>
      {msg && <div className="down">{msg}</div>}
      {data && (
        <>
          <div className="mt-8">
            {last
              ? `最新 ${last.date} 温度${num(last.temperature, 1)}` +
                `（${last.label}）涨停${last.limit_up} ` +
                `跌停${last.limit_down} 炸板率` +
                `${num(last.broken_rate_pct, 1)}% ` +
                `连板高度${last.max_consecutive}`
              : "暂无落库历史（交易时段采集后生成）"}
            {" · "}历史分位 {num(data.current_percentile, 1)}%
          </div>
          <div className="muted">{data.basis}</div>
          <div className="muted">
            公式：{data.temperature_formula}；{data.percentile_note}
          </div>
          {items.length > 1 && (
            <svg width="580" height="120" role="img"
              aria-label="情绪温度曲线">
              <polyline fill="none" stroke="currentColor"
                strokeWidth="2" points={points} />
            </svg>)}
          <table><thead><tr><th>日期</th><th>温度</th><th>涨停</th>
            <th>跌停</th><th>炸板率</th><th>连板高</th>
            <th>涨/跌家数</th><th>成交额</th></tr></thead>
            <tbody>
              {[...items].reverse().slice(0, 30).map((d) => (
                <tr key={d.date}><td>{d.date}</td>
                  <td>{num(d.temperature, 1)} {d.label}</td>
                  <td>{d.limit_up}</td><td>{d.limit_down}</td>
                  <td>{num(d.broken_rate_pct, 1)}%</td>
                  <td>{d.max_consecutive}</td>
                  <td>{d.up}/{d.down}</td>
                  <td>{num(d.total_amount / 1e12)}万亿</td></tr>))}
            </tbody></table>
        </>)}
    </section>
  );
}

/** 5) Cninfo announcement PDF parsing into evidence. */
export function AnnouncementsPage() {
  const [code, setCode] = useState("000525");
  const [data, setData] = useState<AnnouncementPdfReport | null>(null);
  const [msg, setMsg] = useState("");
  const load = async () => {
    setMsg("解析中…");
    try {
      setData(await api7.announcementPdf(code.trim()));
      setMsg("");
    } catch (e) {
      setMsg(`公告解析失败：${String(e)}`);
    }
  };
  return (
    <section className="card">
      <h3>公告 PDF 解析（巨潮）</h3>
      <div className="muted">
        抽营收/净利/回购/增减持/质押等关键数字并带原文上下文；
        解析失败明示，不推断补数。
      </div>
      <div className="row mt-8">
        <input value={code} onChange={(e) => setCode(e.target.value)}
          placeholder="股票代码" />
        <button onClick={load}>解析最新公告</button>
      </div>
      {msg && <div className="muted">{msg}</div>}
      {data?.error && <div className="down">{data.error}</div>}
      {data?.items.map((item, i) => (
        <div key={i} className="mt-8">
          <a href={item.pdf_url} target="_blank" rel="noreferrer">
            {item.title}</a>
          <span className="muted"> · {item.status}
            {item.error ? ` · ${item.error}` : ""}</span>
          {item.facts.map((f, j) => (
            <div key={j} className="muted">
              {f.label}：{f.value}｜{f.context}
            </div>))}
          {item.status === "ok" && !item.facts.length && (
            <div className="muted">未抽到关键数字</div>)}
        </div>))}
    </section>
  );
}
