import type { CapitalSignals } from "../api";
import { cls, pct } from "../lib/format";
import { StockLink } from "../components/StockLink";

const PART_LABEL: Record<string, string> = {
  billboard: "龙虎榜", block_trade: "大宗交易",
  fund_flow: "资金流", snapshot: "全市场行情快照",
};

export function CapitalPage({ capital, error, onRefresh }: {
  capital: CapitalSignals | null; error: string;
  onRefresh: () => void;
}) {
  const billboardMissing = !!capital
    && (!capital.trade_date || !!capital.errors.billboard);
  const blockMissing = !!capital
    && (!capital.block_trade_date || !!capital.errors.block_trade);
  return (
              <>
                <section className="card">
                  <h3>机构与主力信号（龙虎榜盘后 · 量价推断）</h3>
                  <div className="muted">
                    {capital
                      ? `${capital.today ? `今天 ${capital.today}` +
                          (capital.is_trading_day_today === false
                            ? "（非交易日）" : "") + " · " : ""}` +
                        `龙虎榜实际数据日期 ${capital.trade_date || "无数据（空缺）"}` +
                        ` · 大宗实际数据日期 ${capital.block_trade_date || "无数据（空缺）"}` +
                        ` · 更新 ${capital.updated_at}` +
                        (capital.cached && !capital.stale
                          ? " · 这次显示的是缓存，没有重新去抓" : "") +
                        (capital.stale
                          ? " · 没抓到新数据，显示的是旧缓存" : "")
                      : "正在抓取龙虎榜/大宗与全市场快照…"}
                  </div>
                  {capital?.data_notes?.map((note, i) => (
                    <div className="down" key={i}>{note}</div>))}
                  {capital?.sources && (
                    <div className="muted">
                      数据来源：龙虎榜 {capital.sources.billboard || "无数据"}
                      {" · "}大宗 {capital.sources.block_trade || "无数据"}
                      {" · "}量价信号 {capital.sources.volume_signals || "无数据"}
                    </div>)}
                  {error && <div className="down">{error}</div>}
                  {capital && Object.entries(capital.errors).map(([k, v]) => (
                    <div className="down" key={k}>
                      {PART_LABEL[k] ?? k}没取到数据（空缺）：{v}
                    </div>))}
                  <button className="mt-8" onClick={onRefresh}>重新抓取</button>
                  {capital && (
                    <div className="muted mt-10">
北向资金：{capital.northbound.note}
                    </div>
                  )}
                </section>
                <section className="two-col">
                  {([["机构净买榜（龙虎榜机构席位）", capital?.institution_net_buy ?? [],
                      capital?.institution_net_buy_total],
                     ["机构净卖榜（龙虎榜机构席位）", capital?.institution_net_sell ?? [],
                      capital?.institution_net_sell_total]
                    ] as const).map(([title, items, total]) => (
                    <div className="card" key={title}>
                      <h3>{title}</h3>
                      {total != null && total > items.length && (
                        <div className="muted">
                          只显示前面{items.length}只，共{total}只，
                          其余{total - items.length}只没显示。
                        </div>)}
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
                      {!items.length && <div className="muted">
                        {billboardMissing
                          ? "龙虎榜没取到数据（空缺），不是没有机构买卖"
                          : "暂无数据"}
                      </div>}
                    </div>
                  ))}
                </section>
                <section className="two-col">
                  {([["主力净流入榜（东方财富四档净额）", capital?.fund_flow?.main_inflow_top ?? []],
                     ["主力净流出榜（东方财富四档净额）", capital?.fund_flow?.main_outflow_top ?? []]
                    ] as const).map(([title, items]) => (
                    <div className="card" key={title}>
                      <h3>{title}</h3>
                      <table><thead><tr><th>股票</th><th>主力净额</th>
                        <th>净占比</th><th>超大单/大单</th><th>当日涨跌</th></tr></thead>
                        <tbody>
                          {items.map((r) => (
                            <tr key={r.code}>
                              <td><StockLink symbol={r.code}>{r.name || "-"}{" "}<span className="muted">{r.code}</span></StockLink></td>
                              <td className={cls(r.main_net_yi ?? 0)}>{r.main_net_yi ?? "-"}亿</td>
                              <td className="muted">{r.main_pct ?? "-"}%</td>
                              <td className="muted">{r.super_large_yi ?? "-"}/{r.large_yi ?? "-"}亿</td>
                              <td className={cls(r.pct ?? 0)}>{r.pct != null ? pct(r.pct) : "-"}</td>
                            </tr>))}
                        </tbody></table>
                      {!items.length && <div className="muted">
                        {capital?.fund_flow && !capital.fund_flow.fetched
                          ? "资金流没取到数据（空缺），不是没有主力买卖"
                          : "暂无数据"}
                      </div>}
                    </div>
                  ))}
                </section>
                {capital?.fund_flow && (
                  <div className="muted">
                    资金流来源：{capital.fund_flow.source} · 更新 {capital.fund_flow.updated_at || "-"}
                    {` · 覆盖 ${capital.fund_flow.fetched}/${capital.fund_flow.total}`}
                    {capital.fund_flow.cached && !capital.fund_flow.stale
                      ? " · 这次显示的是缓存，没有重新去抓" : ""}
                    {capital.fund_flow.stale
                      ? " · 没抓到新数据，显示的是旧缓存" : ""}
                    {!capital.fund_flow.complete && capital.fund_flow.fetched > 0
                      ? ` · 部分分页失败（缺页 ${capital.fund_flow.missing_pages.join(",")}），榜单为已抓取部分` : ""}
                    {capital.fund_flow.error ? ` · 抓取失败：${capital.fund_flow.error}` : ""}
                    <div>{capital.fund_flow.basis}</div>
                  </div>
                )}
                <section className="card">
                  <h3>大宗交易折价榜（折价率大在前）</h3>
                  {capital && !capital.block_trade_date && (
                    <div className="down">
                      大宗实际数据日期无数据（空缺），下面不是今天的大宗。
                    </div>)}
                  {capital?.block_trade_date && (
                    <div className="muted">
                      大宗实际数据日期 {capital.block_trade_date}
                      {capital.block_trade_count != null
                        ? ` · ${capital.block_trade_count}笔` : ""}
                      {capital.block_trade_amount != null
                        ? ` · ${(capital.block_trade_amount / 10000).toFixed(1)}万元`
                        : ""}
                    </div>
                  )}
                  <table><thead><tr><th>股票</th><th>成交价/收盘价</th>
                    <th>折价率</th><th>金额</th><th>买方</th><th>卖方</th></tr></thead>
                    <tbody>
                      {(capital?.block_trade_discounts ?? []).map((r, i) => (
                        <tr key={i}>
                          <td><StockLink symbol={r.symbol ?? r.code}>{r.name}{" "}<span className="muted">{r.code}</span></StockLink></td>
                          <td>{r.deal_price}/{r.close_price}</td>
                          <td className={cls(-r.discount_pct)}>-{r.discount_pct}%</td>
                          <td>{r.amount != null && r.amount < 100000000
                            ? `${(r.amount / 10000).toFixed(1)}万`
                            : `${r.amount_yi}亿`}</td>
                          <td className="muted">{r.buyer}</td>
                          <td className="muted">{r.seller}</td>
                        </tr>))}
                    </tbody></table>
                  {capital?.block_trade_count != null
                    && capital.block_trade_count
                      > capital.block_trade_discounts.length && (
                    <div className="muted">
                      只显示折价最大的{capital.block_trade_discounts.length}笔，
                      共{capital.block_trade_count}笔，
                      其余{capital.block_trade_count
                        - capital.block_trade_discounts.length}笔没显示。
                    </div>)}
                  {!capital?.block_trade_discounts.length &&
                    <div className="muted">
                      {blockMissing
                        ? "大宗没取到数据（空缺），不是没有大宗交易"
                        : "暂无数据"}
                    </div>}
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
