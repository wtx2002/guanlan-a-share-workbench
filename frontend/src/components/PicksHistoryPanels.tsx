import { useEffect, useState } from "react";
import { api6, type PicksCompare, type PicksHistory,
  type PicksPerformance, type ScoreValidation } from "../api";
import { cls, pct } from "../lib/format";
import { StockLink } from "./StockLink";

const BOARDS = [["short", "短线榜"], ["long", "长线榜"]] as const;
const HORIZONS = ["1", "5", "20"] as const;

function fmtPct(v: number | null | undefined): string {
  return v == null ? "缺失" : pct(v);
}

/** AI选股历史：日期+同日多版本切换、两期对比、1/5/20收益成绩单、
 *  样本外对照。全部接现有后端接口，缺失/样本不足明示不编造。 */
export function PicksHistoryPanels() {
  const [dates, setDates] = useState<string[]>([]);
  const [board, setBoard] = useState<string>("short");
  const [date, setDate] = useState("");
  const [version, setVersion] = useState<number | undefined>(undefined);
  const [history, setHistory] = useState<PicksHistory | null>(null);
  const [compareFrom, setCompareFrom] = useState("");
  const [compare, setCompare] = useState<PicksCompare | null>(null);
  const [perf, setPerf] = useState<PicksPerformance | null>(null);
  const [validation, setValidation] =
    useState<ScoreValidation | null>(null);
  const [msg, setMsg] = useState("");

  useEffect(() => {
    api6.picksDates().then((d) => {
      setDates(d.items);
      if (d.items.length) {
        setDate((cur) => cur || d.items[0]);
        setCompareFrom((cur) => cur || d.items[1] || d.items[0]);
      }
    }).catch((e) => setMsg(`榜单日期加载失败：${String(e)}`));
  }, []);

  useEffect(() => {
    if (!date) return;
    setHistory(null); setPerf(null);
    api6.picksHistory(date, board, version)
      .then(setHistory)
      .catch((e) => setMsg(`历史榜单加载失败：${String(e)}`));
    api6.picksPerformance(board, date, version)
      .then(setPerf)
      .catch((e) => setMsg(`收益成绩单加载失败：${String(e)}`));
  }, [date, board, version]);

  useEffect(() => {
    if (!date || !compareFrom) return;
    api6.picksCompare(board, compareFrom, date)
      .then(setCompare).catch(() => setCompare(null));
  }, [board, compareFrom, date]);

  useEffect(() => {
    api6.scoreValidation(board).then(setValidation)
      .catch((e) => setMsg(`样本外对照加载失败：${String(e)}`));
  }, [board]);

  if (!dates.length)
    return <section className="card"><h3>榜单历史与成绩单</h3>
      <div className="muted">
        暂无已保存榜单快照（存当日榜单后才有历史/成绩单，未编造）
        {msg ? ` · ${msg}` : ""}</div></section>;

  return (
    <>
      <section className="card">
        <h3>榜单历史（日期 + 同日多版本）</h3>
        {BOARDS.map(([k, label]) => (
          <button key={k} className={board === k ? "active" : ""}
            onClick={() => { setBoard(k); setVersion(undefined); }}>
            {label}</button>))}
        <select value={date} onChange={(e) => {
          setDate(e.target.value); setVersion(undefined); }}>
          {dates.map((d) => <option key={d} value={d}>{d}</option>)}
        </select>
        {history && history.versions.length > 1 && (
          <select value={version ?? history.version}
            onChange={(e) => setVersion(Number(e.target.value))}>
            {history.versions.map((v) => (
              <option key={v.version} value={v.version}>
                版本 v{v.version}
                {v.count != null ? `（${v.count}只）` : ""}
                {v.research_as_of ? ` · ${v.research_as_of}` : ""}
              </option>))}
          </select>)}
        {msg && <div className="down">{msg}</div>}
        {history ? (
          <>
            <div className="muted">
              {history.date} · {board === "short" ? "短线榜" : "长线榜"}
              {" "}· 版本 v{history.version} · {history.items.length} 只
            </div>
            <table><thead><tr><th>#</th><th>股票</th><th>分</th>
              <th>入榜价</th><th>入榜涨跌</th></tr></thead>
              <tbody>
                {history.items.map((p, i) => (
                  <tr key={p.symbol ?? p.code}>
                    <td>{i + 1}</td>
                    <td><StockLink symbol={p.symbol ?? p.code}>
                      {p.name} <span className="muted">{p.code}</span>
                    </StockLink></td>
                    <td>{p.score}</td>
                    <td>{p.price?.toFixed(2)}</td>
                    <td className={cls(p.pct ?? 0)}>{pct(p.pct ?? 0)}</td>
                  </tr>))}
              </tbody></table>
          </>) : <div className="muted">历史榜单加载中…</div>}
      </section>

      <section className="card">
        <h3>两期榜单对比（新进 / 跌出 / 名次变化）</h3>
        <span className="muted">从 </span>
        <select value={compareFrom}
          onChange={(e) => setCompareFrom(e.target.value)}>
          {dates.map((d) => <option key={d} value={d}>{d}</option>)}
        </select>
        <span className="muted"> 到 {date}</span>
        {compare ? (
          <div className="mt-8">
            <div>新进：{compare.new.length
              ? compare.new.map((r) => (
                <span className="tag" key={r.code}>
                  <StockLink symbol={r.code}>
                    {r.name} #{r.rank}</StockLink></span>))
              : "无"}</div>
            <div>跌出：{compare.dropped.length
              ? compare.dropped.map((r) => (
                <span className="tag" key={r.code}>
                  <StockLink symbol={r.code}>{r.name}</StockLink>
                </span>))
              : "无"}</div>
            <div>名次变化：{compare.moved.length
              ? compare.moved.map((r) => (
                <span className="tag" key={r.code}>
                  <StockLink symbol={r.code}>{r.name}</StockLink>
                  {" "}{r.from_rank}→{r.to_rank}
                  {r.score_delta != null
                    ? `（分${r.score_delta >= 0 ? "+" : ""}${r.score_delta}）`
                    : ""}
                </span>))
              : "无"}</div>
          </div>) : <div className="muted">对比数据缺失（快照不足）</div>}
      </section>

      <section className="card">
        <h3>入榜后 1/5/20 日收益成绩单</h3>
        {perf ? (
          <>
            <div className="muted">
              价格来源 {perf.price_source} · 基准 {perf.benchmark_source}
              {perf.benchmark_available === false
                ? "（基准缺失，超额不计算）" : ""}
              {perf.calendar?.status && perf.calendar.status !== "ok"
                ? ` · 日历状态 ${perf.calendar.status}` +
                  (perf.calendar.coverage_end
                    ? `（覆盖至 ${perf.calendar.coverage_end}）` : "")
                : ""}
            </div>
            <table><thead><tr><th>期限</th><th>样本</th>
              <th>平均收益</th><th>平均超额</th></tr></thead>
              <tbody>
                {HORIZONS.map((h) => {
                  const s = perf.summary[h];
                  return s ? (
                    <tr key={h}><td>{h}日</td>
                      <td>{s.count_ok}/{s.count_total}
                        {s.status !== "ok" ? "（样本不足）" : ""}</td>
                      <td className={cls(s.avg_return_pct ?? 0)}>
                        {fmtPct(s.avg_return_pct)}</td>
                      <td className={cls(s.avg_relative_return_pct ?? 0)}>
                        {fmtPct(s.avg_relative_return_pct)}</td></tr>
                  ) : null;
                })}
              </tbody></table>
            <table><thead><tr><th>#</th><th>股票</th><th>入榜价</th>
              {HORIZONS.map((h) => <th key={h}>{h}日收益/超额</th>)}
              </tr></thead>
              <tbody>
                {perf.items.map((r) => (
                  <tr key={r.code}><td>{r.rank}</td>
                    <td><StockLink symbol={r.symbol || r.code}>
                      {r.name} <span className="muted">{r.code}</span>
                    </StockLink></td>
                    <td>{r.entry_price ?? "缺失"}</td>
                    {HORIZONS.map((h) => {
                      const x = r.horizons[h];
                      return <td key={h}
                        className={cls(x?.return_pct ?? 0)}>
                        {x && x.status === "ok"
                          ? `${fmtPct(x.return_pct)} / ` +
                            fmtPct(x.relative_return_pct)
                          : `缺失${x?.reason ? `（${x.reason}）` : ""}`}
                      </td>;
                    })}
                  </tr>))}
              </tbody></table>
          </>) : <div className="muted">成绩单加载中…</div>}
      </section>

      <section className="card">
        <h3>评分样本外对照（四维分 vs 纯涨幅 vs 基准）</h3>
        {validation ? (
          <>
            <div className="muted">
              {validation.date_from ?? "-"} 至 {validation.date_to ?? "-"}
              {" "}· 队列 {validation.cohorts_total} · Top{validation.top_n}
              {" "}· 成本 {validation.cost_bps_per_side}bps/边
              {" "}· 基准 {validation.benchmark_symbol}
              {" "}· 状态 {validation.status}
            </div>
            {validation.conclusion
              ? <div>{validation.conclusion}</div>
              : <div className="muted">
                  样本不足，无结论（需每期限至少
                  {validation.min_cohorts} 个可用队列）</div>}
            <table><thead><tr><th>期限</th><th>评分净超额（配对）</th>
              <th>纯涨幅净超额（配对）</th><th>差(pp)</th>
              <th>配对天数</th><th>覆盖率</th>
              <th>基准收益</th></tr></thead>
              <tbody>
                {HORIZONS.map((h) => {
                  const e = validation.horizons[h];
                  if (!e) return null;
                  const paired = e.paired_cohorts;
                  return (
                    <tr key={h}><td>{h}日
                      {e.status !== "ok" ? "（样本不足）" : ""}</td>
                      <td>{fmtPct(paired
                        ? paired.score_avg_net_relative_return_pct
                        : e.score.avg_net_relative_return_pct)}</td>
                      <td>{fmtPct(paired
                        ? paired.pct_only_avg_net_relative_return_pct
                        : e.pct_only.avg_net_relative_return_pct)}</td>
                      <td>{e.score_minus_pct_net_relative_pp == null
                        ? "缺失"
                        : e.score_minus_pct_net_relative_pp}</td>
                      <td>{paired ? paired.days : "缺失"}</td>
                      <td>{e.score.coverage == null ? "缺失"
                        : `${(e.score.coverage * 100).toFixed(0)}%`}</td>
                      <td>{fmtPct(e.score.benchmark_return_pct)}</td>
                    </tr>);
                })}
              </tbody></table>
            <div className="muted">{validation.method}</div>
            {validation.limitations.map((l) => (
              <div className="muted" key={l}>限制：{l}</div>))}
          </>) : <div className="muted">样本外对照加载中…</div>}
      </section>
    </>
  );
}
