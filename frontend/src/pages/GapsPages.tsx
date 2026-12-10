import { useEffect, useState } from "react";
import { api8, type GapRecord, type ScreenerCondition } from "../api";

const num = (v: unknown, digits = 2) =>
  typeof v === "number" ? v.toFixed(digits) : "无数据";
const arr = (v: unknown): GapRecord[] =>
  Array.isArray(v) ? (v as GapRecord[]) : [];
const rec = (v: unknown): GapRecord =>
  v && typeof v === "object" ? (v as GapRecord) : {};

const pctText = (v: unknown, digits = 2) =>
  typeof v === "number" ? `${v.toFixed(digits)}%` : "无数据（空缺）";
const countText = (v: unknown) =>
  typeof v === "number" ? `${v}只` : "无数据（空缺）";

/** 1) 涨停复盘闭环 */
export function LimitReviewView({ data }: { data: GapRecord }) {
  const me = rec(data.money_effect);
  const basis = rec(data.basis);
  const cohort = arr(data.cohort);
  const missingCodes = Array.isArray(data.missing_codes)
    ? data.missing_codes.map(String) : [];
  const missingCount = typeof data.missing_count === "number"
    ? data.missing_count : missingCodes.length;
  return (
    <section className="card">
      <h3>涨停复盘（样本日涨停股在行情日的表现 · 连板梯队 · 赚钱效应）</h3>
      {data.status === "insufficient_data" && (
        <div className="down">{String(data.detail ?? "样本无数据")}</div>)}
      {arr(data.data_notes).map((note, i) => (
        <div className="down" key={i}>{String(note)}</div>))}
      {typeof data.sample_gap_note === "string" && (
        <div className="down">{data.sample_gap_note}</div>)}
      {typeof data.snapshot_note === "string" && (
        <div className="down">{data.snapshot_note}</div>)}
      <div className="muted">
        {typeof data.today === "string" && (
          <>今天 {data.today}
            {data.is_trading_day_today === false ? "（非交易日）" : ""}
            {" · "}</>)}
        行情实际数据日期 {String(
          data.actual_data_date ?? data.snapshot_date ?? "无数据（空缺）")}
        {" · "}样本日 {String(data.sample_date ?? "无数据（空缺）")}
        {" · "}样本{countText(data.sample_count)}
        {" · "}有行情{countText(data.matched_count)}
        {" · "}缺行情{missingCount}只
        {missingCodes.length ? `（${missingCodes.join("、")}）` : ""}
        {" · "}行情日涨停{countText(data.today_limit_up)}
        {typeof data.snapshot_stock_count === "number"
          ? ` · 快照共${data.snapshot_stock_count}只股票` : ""}
      </div>
      {typeof data.source_note === "string" && (
        <div className="muted">{data.source_note}</div>)}
      <table><tbody><tr>
        <td>晋级率</td><td>{pctText(me.promotion_rate_pct, 1)}</td>
        <td>收红率</td><td>{pctText(me.red_rate_pct, 1)}</td>
        <td>平均涨幅</td><td>{pctText(me.avg_pct)}</td>
        <td>中位涨幅</td><td>{pctText(me.median_pct)}</td>
        <td>打板近似胜率</td><td>{pctText(me.board_trade_win_rate_pct, 1)}</td>
        <td>炸板/跌停</td>
        <td>{String(me.broken_today ?? "无数据")}/{String(me.limit_down_today ?? "无数据")}</td>
      </tr></tbody></table>
      <h4>连板梯队</h4>
      {arr(data.ladder).map((row) => (
        <div key={String(row.height)}>
          <span className="tag">{String(row.height)}板 ×{String(row.count)}</span>
          {arr(row.stocks).map((s) => (
            <span key={String(s.code)} className="tag">
              {String(s.name)}({String(s.code)})
              {s.height_truncated ? "（高度为下限）" : ""}
            </span>))}
        </div>))}
      {!arr(data.ladder).length && (
        <div className="muted">行情日无涨停梯队数据（空缺或确实没有涨停）</div>)}
      <h4>样本股在行情日的表现</h4>
      {cohort.length > 60 && (
        <div className="muted">
          只显示前面60只，共{cohort.length}只，
          其余{cohort.length - 60}只没显示。
        </div>)}
      {!cohort.length && (
        <div className="muted">样本股表现无数据（空缺），没有编数。</div>)}
      <table><thead><tr><th>股票</th><th>样本日高度</th><th>行情日涨幅</th>
        <th>开盘涨幅</th><th>状态</th><th>打板近似收益</th></tr></thead>
        <tbody>
          {cohort.slice(0, 60).map((r) => (
            <tr key={String(r.code)}>
              <td>{String(r.name)}({String(r.code)})</td>
              <td>{String(r.yesterday_height)}板</td>
              <td>{pctText(r.pct)}</td><td>{pctText(r.open_pct)}</td>
              <td>{r.limit_up_today ? "晋级涨停"
                : r.broken_today ? "炸板"
                : r.limit_down_today ? "跌停" : "未晋级"}</td>
              <td>{pctText(r.board_trade_return_pct)}</td>
            </tr>))}
        </tbody></table>
      {Object.values(basis).map((t, i) => (
        <div key={i} className="muted">{String(t)}</div>))}
    </section>
  );
}

export function LimitReviewPage() {
  const [data, setData] = useState<GapRecord | null>(null);
  const [msg, setMsg] = useState("");
  useEffect(() => {
    api8.limitReview().then(setData)
      .catch((e) => setMsg(`涨停复盘加载失败：${String(e)}`));
  }, []);
  return <>{msg && <div className="down">{msg}</div>}
    {data ? <LimitReviewView data={data} />
      : <section className="card">加载中…</section>}</>;
}

/** 2) 异动原因卡 */
export function ReasonCardsView({ data }: { data: GapRecord }) {
  return (
    <section className="card">
      <h3>异动股原因卡（公告/新闻/板块/政策出处与可信度）</h3>
      <div className="muted">{String(data.basis ?? "")}</div>
      {arr(data.cards).map((card) => {
        const latest = rec(card.latest);
        return (
          <div key={String(card.code)} className="news-item">
            <b>{String(card.name)}({String(card.code)})</b>
            <span className="tag">{String(latest.kind_label ?? "")}</span>
            <span className="tag">{String(card.conclusion)}</span>
            <span className="muted"> {String(latest.time ?? "")} 涨幅
              {num(latest.pct)}%</span>
            <div className="muted">{String(card.conclusion_detail ?? "")}</div>
            {arr(card.evidence).map((e, i) => (
              <div key={i} className="muted">
                [{String(e.label)}·{String(e.source)}·{String(e.relation)}]
                {e.url ? <a href={String(e.url)} target="_blank"
                  rel="noreferrer">{String(e.title)}</a>
                  : String(e.title)}
                <span> {String(e.time ?? "")}</span>
              </div>))}
            {arr(card.policy_context).map((e, i) => (
              <div key={`p${i}`} className="muted">
                [政策上下文·只作背景]{String(e.title)}
              </div>))}
            {arr(card.sector_evidence).map((e, i) => (
              <div key={`s${i}`} className="muted">
                板块：{String(e.name)} {num(e.pct)}%
                （{String(e.attribution)}）
              </div>))}
            {typeof card.sector_note === "string" && (
              <div className="muted">{card.sector_note}</div>)}
          </div>
        );
      })}
      {!arr(data.cards).length && (
        <div className="muted">今日暂无异动记录</div>)}
    </section>
  );
}

export function ReasonCardsPage() {
  const [data, setData] = useState<GapRecord | null>(null);
  const [msg, setMsg] = useState("");
  useEffect(() => {
    api8.reasonCards().then(setData)
      .catch((e) => setMsg(`原因卡加载失败：${String(e)}`));
  }, []);
  return <>{msg && <div className="down">{msg}</div>}
    {data ? <ReasonCardsView data={data} />
      : <section className="card">加载中…</section>}</>;
}

/** 3) 一句话选股 + 条件选股器 */
export function ScreenerPage() {
  const [text, setText] = useState(
    "市值大于500亿、PE小于20、ROE不低于10%的股票，排除ST");
  const [conditions, setConditions] = useState<ScreenerCondition[]>([]);
  const [unparsed, setUnparsed] = useState<string[]>([]);
  const [result, setResult] = useState<GapRecord | null>(null);
  const [msg, setMsg] = useState("");
  const parse = async () => {
    try {
      const d = await api8.screenerParse(text);
      setConditions(d.conditions);
      setUnparsed(d.unparsed);
      setMsg(d.note);
    } catch (e) { setMsg(String(e)); }
  };
  const run = async () => {
    try {
      setMsg("筛选中…");
      setResult(await api8.screenerRun({ conditions }));
      setMsg("");
    } catch (e) { setMsg(`筛选失败：${String(e)}`); }
  };
  return (
    <section className="card">
      <h3>一句话选股 + 条件选股器</h3>
      <div className="muted">
        中文描述财务/市值/涨跌/成交/板块条件；解析结果可改可删，
        无法解析明示不编造；财务条件只判定已取到真实披露摘要的股票。
      </div>
      <div className="row mt-8">
        <input value={text} onChange={(e) => setText(e.target.value)}
          style={{ minWidth: 420 }} />
        <button onClick={parse}>解析</button>
        <button className="ml-8" onClick={run}
          disabled={!conditions.length}>按条件筛选</button>
      </div>
      {msg && <div className="muted mt-8">{msg}</div>}
      {unparsed.length > 0 && (
        <div className="down">无法解析片段：{unparsed.join("、")}</div>)}
      {conditions.map((c, i) => (
        <div key={i} className="row mt-8">
          <span className="tag">{c.label ?? c.field} {c.op}</span>
          <input value={String(c.value)} onChange={(e) => {
            const next = [...conditions];
            const v = Number(e.target.value);
            next[i] = { ...c, value: Number.isNaN(v)
              ? e.target.value : v };
            setConditions(next);
          }} />
          <span className="muted">{c.unit ?? ""}（{c.source ?? ""}）</span>
          <button onClick={() =>
            setConditions(conditions.filter((_, j) => j !== i))}>
            删除</button>
        </div>))}
      {result && (
        <>
          <div className="mt-8">
            命中 {String(result.matched_count)} 只 / 股票池
            {String(result.universe_count)} 只（
            {String(result.universe_source ?? "")}）
            {typeof result.candidate_pool_note === "string"
              ? ` · ${result.candidate_pool_note}` : ""}
          </div>
          <div className="muted">
            财务缺失排除 {String(result.missing_financial_excluded ?? 0)} 只 ·
            行情缺失排除 {String(result.missing_quote_excluded ?? 0)} 只
            {arr(result.degraded).length
              ? ` · 降级：${arr(result.degraded).join("；")}` : ""}
          </div>
          <table><thead><tr><th>股票</th><th>涨幅</th><th>PE</th>
            <th>PB</th><th>市值(亿)</th><th>条件实际值</th></tr></thead>
            <tbody>
              {arr(result.results).map((r) => (
                <tr key={String(r.code)}>
                  <td>{String(r.name)}({String(r.code)})</td>
                  <td>{num(r.pct)}%</td><td>{num(r.per)}</td>
                  <td>{num(r.pb)}</td><td>{num(r.mktcap_yi, 0)}</td>
                  <td className="muted">
                    {Object.entries(rec(r.values)).map(([k, v]) =>
                      `${k}=${typeof v === "number"
                        ? v.toFixed(2) : String(v)}`).join(" ")}
                  </td>
                </tr>))}
            </tbody></table>
          <div className="muted">{String(result.basis ?? "")}</div>
        </>)}
    </section>
  );
}

/** 4) 事件风险日历 */
export function EventCalendarView({ data }: { data: GapRecord }) {
  const categories = rec(data.categories);
  return (
    <section className="card">
      <h3>事件风险日历（财报预约/解禁/分红/增减持/质押/两融）</h3>
      <div className="muted">{String(data.basis ?? "")}</div>
      <div className="mt-8">
        {Object.entries(categories).map(([key, v]) => {
          const c = rec(v);
          return <span key={key} className="tag">
            {String(c.label)}：{String(c.status)}
            （{String(c.count)}/{String(c.total ?? "-")}）
            {c.error ? ` ${String(c.error)}` : ""}
          </span>;
        })}
      </div>
      <table><thead><tr><th>日期</th><th>类别</th><th>股票</th>
        <th>事件</th><th>风险</th><th>来源</th></tr></thead>
        <tbody>
          {arr(data.events).slice(0, 200).map((e, i) => (
            <tr key={i}>
              <td>{String(e.date)}</td>
              <td>{String(e.category_label)}</td>
              <td>{String(e.name)}({String(e.code)})</td>
              <td>{String(e.title)}
                <div className="muted">{String(e.detail ?? "")}</div></td>
              <td>{String(e.risk)}</td>
              <td className="muted">{String(e.source)}</td>
            </tr>))}
        </tbody></table>
      {!arr(data.events).length && (
        <div className="muted">该范围内无事件（或数据源无数据，见上方状态）</div>)}
    </section>
  );
}

export function EventCalendarPage() {
  const [scope, setScope] = useState("watchlist");
  const [data, setData] = useState<GapRecord | null>(null);
  const [msg, setMsg] = useState("");
  useEffect(() => {
    setData(null);
    api8.eventCalendar(scope).then(setData)
      .catch((e) => setMsg(`事件日历加载失败：${String(e)}`));
  }, [scope]);
  return (
    <>
      <section className="card">
        <label>范围：
          <select value={scope} onChange={(e) => setScope(e.target.value)}>
            <option value="watchlist">自选</option>
            <option value="market">全市场重点</option>
          </select>
        </label>
        <span className="muted"> 自选过滤只是展示，不改变只推自选规则</span>
        {msg && <div className="down">{msg}</div>}
      </section>
      {data ? <EventCalendarView data={data} />
        : <section className="card">加载中…</section>}
    </>
  );
}

/** E) 估值相对坐标 */
export function ValuationView({ data }: { data: GapRecord }) {
  const history = rec(data.history);
  const industry = rec(data.industry);
  const row = (label: string, v: unknown) => {
    const r = rec(v);
    // 当前值只认后端 latest 日判定：末日无效时 current 为空，
    // 显示原因，历史分布标注截至日期，不冒充当前。
    return (
      <tr><td>{label}</td>
        <td>{typeof r.current === "number" ? num(r.current)
          : String(r.current_detail ?? r.detail ?? "无数据")}</td>
        <td>{typeof r.percentile_pct === "number"
          ? `${num(r.percentile_pct, 1)}%`
          : String(r.detail ?? "无数据")}</td>
        <td>{num(r.median)}</td>
        <td>{String(r.samples ?? 0)}日 {String(r.from ?? "")}至{String(r.to ?? "")}</td>
      </tr>);
  };
  return (
    <section className="card">
      <h3>估值相对坐标（{String(data.code ?? "")}）</h3>
      <table><thead><tr><th>指标</th><th>当前</th><th>历史分位</th>
        <th>历史中位数</th><th>样本</th></tr></thead>
        <tbody>{row("PE", history.pe)}{row("PB", history.pb)}</tbody>
      </table>
      <div className="mt-8">
        同板块：{String(industry.board_name ?? "归属无数据")}
        {industry.status === "ok" && (
          <> · PE中位数{num(rec(industry.pe).median)}（偏离
            {num(rec(industry.pe).deviation_pct, 1)}%）· PB中位数
            {num(rec(industry.pb).median)}（偏离
            {num(rec(industry.pb).deviation_pct, 1)}%）</>)}
      </div>
      <div className="muted">{String(data.basis ?? "")}</div>
      {arr(data.errors).map((e, i) => (
        <div key={i} className="down">{String(e)}</div>))}
    </section>
  );
}

export function ValuationPage() {
  const [symbol, setSymbol] = useState("600519");
  const [data, setData] = useState<GapRecord | null>(null);
  const [msg, setMsg] = useState("");
  const load = async () => {
    setMsg("计算中…");
    try {
      setData(await api8.valuation(symbol.trim()));
      setMsg("");
    } catch (e) { setMsg(`估值坐标失败：${String(e)}`); }
  };
  return (
    <>
      <section className="card">
        <div className="row">
          <input value={symbol} onChange={(e) => setSymbol(e.target.value)}
            placeholder="股票代码" />
          <button onClick={load}>查看估值坐标</button>
        </div>
        {msg && <div className="muted">{msg}</div>}
      </section>
      {data && <ValuationView data={data} />}
    </>
  );
}
