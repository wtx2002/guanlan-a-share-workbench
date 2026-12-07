import { useEffect, useState } from "react";
import { api2, api3, api8, type BacktestResult, type GapRecord } from "../api";
import { EquityChart } from "../charts";
import { cls, pct } from "../lib/format";

export function LabPage({ symbol, setSymbol, strategy, setStrategy,
  strategies, onRun: _onRun, error, result }: {
  symbol: string; setSymbol: (v: string) => void;
  strategy: string; setStrategy: (v: string) => void;
  strategies: { id: string; label: string }[];
  onRun: () => void; error: string; result: BacktestResult | null;
}) {
  // Benchmark: backtest API has no benchmark field, so fetch the
  // SSE index daily K via the existing kline endpoint and normalise
  // to the strategy's starting equity; failure = stated missing.
  const [realCosts, setRealCosts] = useState(true);
  const [minCommission, setMinCommission] = useState(true);
  const [timing, setTiming] = useState("none");
  const [localResult, setLocalResult] =
    useState<BacktestResult | null>(null);
  const [portfolioSymbols, setPortfolioSymbols] =
    useState("600519,000001,000858");
  const [maxPositions, setMaxPositions] = useState("3");
  const [maxPositionPct, setMaxPositionPct] = useState("40");
  const [portfolio, setPortfolio] = useState<GapRecord | null>(null);
  const [labMsg, setLabMsg] = useState("");
  const shown = localResult ?? result;
  const runWithCosts = async () => {
    const extra = `&real_costs=${realCosts}` +
      `&min_commission_on=${minCommission}` +
      `&stamp_tax_rate=0.0005&commission_rate=0.00025` +
      `&slippage=0.001&timing_mode=${timing}`;
    try {
      setLocalResult(await api2.backtest(symbol, strategy, extra));
      setLabMsg("");
    } catch (e) { setLabMsg(String(e)); }
  };
  const runPortfolio = async () => {
    try {
      setLabMsg("组合回测中…");
      setPortfolio(await api8.portfolioBacktest({
        symbols: portfolioSymbols.split(/[,，\s]+/).filter(Boolean),
        strategy, real_costs: realCosts,
        min_commission_on: minCommission, slippage: 0.001,
        timing_mode: timing,
        max_positions: Number(maxPositions),
        max_position_pct: Number(maxPositionPct) / 100 }));
      setLabMsg("");
    } catch (e) { setLabMsg(String(e)); }
  };
  const [benchmark, setBenchmark] =
    useState<{ date: string; equity: number }[] | null>(null);
  useEffect(() => {
    setBenchmark(null);
    if (!shown?.equity_curve.length) return;
    let alive = true;
    api3.kline("sh000001", Math.min(800, shown.bars + 20))
      .then((d) => {
        if (!alive) return;
        const byDate = new Map(d.bars.map((b) => [b.date, b.close]));
        const start = shown.equity_curve[0];
        const base = byDate.get(start.date)
          ?? d.bars.find((b) => b.date >= start.date)?.close;
        if (!base) return;
        setBenchmark(shown.equity_curve.flatMap((p) => {
          const c = byDate.get(p.date);
          return c ? [{ date: p.date,
            equity: start.equity * c / base }] : [];
        }));
      })
      .catch(() => { /* chart states benchmark missing */ });
    return () => { alive = false; };
  }, [shown]);
  return (
              <section className="card">
                <h3>策略实验室（日K回测 · 不自动下单）</h3>
                <input value={symbol} onChange={(e) => setSymbol(e.target.value)}
                  placeholder="股票代码，如 600519" />
                <select value={strategy} onChange={(e) => setStrategy(e.target.value)}>
                  {strategies.map((s) =>
                    <option key={s.id} value={s.id}>{s.label}</option>)}
                </select>
                <button onClick={runWithCosts} className="ml-8">运行回测</button>
                <label className="muted ml-8">
                  <input type="checkbox" checked={realCosts}
                    onChange={(e) => setRealCosts(e.target.checked)} />
                  真实非对称成本（佣金0.025%/印花税0.05%/滑点0.1%）
                </label>
                <label className="muted ml-8">
                  <input type="checkbox" checked={minCommission}
                    onChange={(e) => setMinCommission(e.target.checked)} />
                  最低佣金5元
                </label>
                <label className="muted ml-8">择时
                  <select value={timing}
                    onChange={(e) => setTiming(e.target.value)}>
                    <option value="none">无择时</option>
                    <option value="index_ma20">沪深300站上20日线</option>
                    <option value="sentiment">情绪温度≥50</option>
                  </select>
                </label>
                <div className="row mt-8">
                  <input value={portfolioSymbols}
                    onChange={(e) => setPortfolioSymbols(e.target.value)}
                    placeholder="组合股票代码，逗号分隔" />
                  <input value={maxPositions}
                    onChange={(e) => setMaxPositions(e.target.value)}
                    placeholder="最大持股数" />
                  <input value={maxPositionPct}
                    onChange={(e) => setMaxPositionPct(e.target.value)}
                    placeholder="单票上限%" />
                  <button onClick={runPortfolio}>多股组合回测</button>
                </div>
                {labMsg && <div className="muted">{labMsg}</div>}
                {portfolio && (
                  <div className="mt-8">
                    组合回测：总收益{String(portfolio.total_return_pct)}% ·
                    最大回撤{String(portfolio.max_drawdown_pct)}% ·
                    交易{String(portfolio.trades)}次 · 胜率
                    {String(portfolio.win_rate)}% · 平均现金闲置
                    {String(portfolio.avg_cash_ratio_pct)}% · 总费用
                    {String(portfolio.total_fees)}元 · 择时拦截
                    {String(portfolio.timing_blocked_count)}次
                    <div className="muted">
                      {String(portfolio.data_limitations ?? "")}</div>
                  </div>)}
                {error && <div className="down">{error}</div>}
                {shown && (
                  <div className="mt-14">
                    <div className="muted">{shown.symbol} · {shown.start} 至
                      {shown.end} · {shown.bars} 根日K · 数据源 {shown.source}</div>
                    <table><tbody><tr>
                      <td>交易次数</td><td>{shown.trades}</td>
                      <td>胜率</td><td>{shown.win_rate}%</td>
                      <td>总收益</td><td className={cls(shown.total_return_pct)}>
                        {pct(shown.total_return_pct)}</td>
                      <td>最大回撤</td><td className="down">
                        {pct(shown.max_drawdown_pct)}</td>
                      <td>夏普</td><td>{shown.sharpe}</td>
                    </tr></tbody></table>
                    <EquityChart curve={shown.equity_curve}
                      trades={shown.trade_list}
                      benchmark={benchmark} />
                    {shown.open_position && (
                      <div className="muted">
                        未平仓估值：{shown.open_position.mark_date}
                        {" "}浮动{shown.open_position.unrealized_pct}%
                        （{shown.open_position.note}）
                      </div>)}
                    {shown.data_limitations && (
                      <div className="muted">
                        数据限制：{shown.data_limitations}</div>)}
                    <table><thead><tr><th>买入</th><th>价格</th><th>卖出</th>
                      <th>价格</th><th>净收益</th><th>费用</th></tr></thead><tbody>
                      {shown.trade_list.map((t, i) => (
                        <tr key={i}><td>{t.date}</td><td>{t.price}</td>
                          <td>{t.exit_date}</td><td>{t.exit_price}</td>
                          <td className={cls(t.return_pct)}>{pct(t.return_pct)}</td>
                          <td>{(t.entry_fees ?? 0) + (t.exit_fees ?? 0)}</td></tr>
                      ))}
                    </tbody></table>
                    <div className="muted">
                      总费用{shown.total_fees ?? "含在旧对称成本内"}元 ·
                      择时拦截{shown.timing_blocked_count ?? 0}次
                    </div>
                    <div className="muted">{shown.disclaimer}</div>
                  </div>
                )}
              </section>
  );
}
