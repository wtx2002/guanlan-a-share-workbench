import type { CapitalSignals } from "../api";
import { cls, pct } from "../lib/format";
import { StockLink } from "../components/StockLink";

export function CapitalPage({ capital, error, onRefresh }: {
  capital: CapitalSignals | null; error: string;
  onRefresh: () => void;
}) {
  return (
              <>
                <section className="card">
                  <h3>机构与主力信号（龙虎榜盘后 · 量价推断）</h3>
                  <div className="muted">
                    {capital
                      ? `龙虎榜交易日 ${capital.trade_date} · 更新 ${capital.updated_at}` +
                        (capital.stale ? " · 数据源暂时失败，显示缓存" : "")
                      : "正在抓取龙虎榜/大宗/北向与全市场快照…"}
                  </div>
                  {error && <div className="down">{error}</div>}
                  {capital && Object.entries(capital.errors).map(([k, v]) => (
                    <div className="down" key={k}>{k} 数据源失败：{v}</div>))}
                  <button className="mt-8" onClick={onRefresh}>重新抓取</button>
                  {capital && (
                    <div className="muted mt-10">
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
                              <td><StockLink symbol={r.code}>{r.name || "-"}{" "}<span className="muted">{r.code}</span></StockLink></td>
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
                          <td><StockLink symbol={r.code}>{r.name}{" "}<span className="muted">{r.code}</span></StockLink></td>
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
                          <b><StockLink symbol={r.code}>{r.name}</StockLink></b>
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
  );
}
