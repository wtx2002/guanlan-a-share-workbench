import type { BacktestResult } from "../api";
import { EquityChart } from "../charts";
import { cls, pct } from "../lib/format";

export function LabPage({ symbol, setSymbol, strategy, setStrategy,
  strategies, onRun, error, result }: {
  symbol: string; setSymbol: (v: string) => void;
  strategy: string; setStrategy: (v: string) => void;
  strategies: { id: string; label: string }[];
  onRun: () => void; error: string; result: BacktestResult | null;
}) {
  return (
              <section className="card">
                <h3>策略实验室（日K回测 · 不自动下单）</h3>
                <input value={symbol} onChange={(e) => setSymbol(e.target.value)}
                  placeholder="股票代码，如 600519" />
                <select value={strategy} onChange={(e) => setStrategy(e.target.value)}>
                  {strategies.map((s) =>
                    <option key={s.id} value={s.id}>{s.label}</option>)}
                </select>
                <button onClick={onRun} className="ml-8">运行回测</button>
                {error && <div className="down">{error}</div>}
                {result && (
                  <div className="mt-14">
                    <div className="muted">{result.symbol} · {result.start} 至
                      {result.end} · {result.bars} 根日K · 数据源 {result.source}</div>
                    <table><tbody><tr>
                      <td>交易次数</td><td>{result.trades}</td>
                      <td>胜率</td><td>{result.win_rate}%</td>
                      <td>总收益</td><td className={cls(result.total_return_pct)}>
                        {pct(result.total_return_pct)}</td>
                      <td>最大回撤</td><td className="down">
                        {pct(result.max_drawdown_pct)}</td>
                      <td>夏普</td><td>{result.sharpe}</td>
                    </tr></tbody></table>
                    <EquityChart curve={result.equity_curve} />
                    <table><thead><tr><th>买入</th><th>价格</th><th>卖出</th>
                      <th>价格</th><th>收益</th></tr></thead><tbody>
                      {result.trade_list.map((t, i) => (
                        <tr key={i}><td>{t.date}</td><td>{t.price}</td>
                          <td>{t.exit_date}</td><td>{t.exit_price}</td>
                          <td className={cls(t.return_pct)}>{pct(t.return_pct)}</td></tr>
                      ))}
                    </tbody></table>
                    <div className="muted">{result.disclaimer}</div>
                  </div>
                )}
              </section>
  );
}
