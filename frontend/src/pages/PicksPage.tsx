import type { Pick, Picks } from "../api";
import { cls, pct, yi } from "../lib/format";
import { CREDIBILITY_LABEL } from "../lib/labels";
import { StockLink } from "../components/StockLink";
import { PicksHistoryPanels } from "../components/PicksHistoryPanels";

export function PicksPage({ picks, error, bulletin, onRefresh, onDaily }: {
  picks: Picks | null; error: string; bulletin: string;
  onRefresh: () => void; onDaily: () => void;
}) {
  return (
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
                  {picks?.sentiment_gate && (
                    <div className="muted">
                      情绪温度过滤：{picks.sentiment_gate.note}
                      {picks.sentiment_gate.filtered
                        ? ` · 已过滤${picks.sentiment_gate.filtered}只`
                        : ""}
                    </div>)}
                  {picks?.long_risk_screen && (
                    <div className="muted">
                      长线排雷：候选池{picks.long_risk_screen.pool}只 ·
                      红线剔除{picks.long_risk_screen.excluded}只 ·
                      财务摘要取到{picks.long_risk_screen.financial_found}只
                    </div>)}
                  {(picks?.long_excluded ?? []).map((x) => (
                    <div key={x.code} className="down">
                      长线剔除 {x.name}({x.code})：{x.reasons.join("；")}
                    </div>))}
                  {error && <div className="down">{error}</div>}
                  <button className="mt-8" onClick={onRefresh}>重新分析</button>
                  <button className="mt-8 ml-8" onClick={onDaily}>存当日榜单并生成播报</button>
                  {bulletin && <pre className="pre-wrap mt-10">{bulletin}</pre>}
                  {picks && (
                    <div className="mt-10">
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
                     ["长线潜力榜 Top15（规模/估值初筛（未核查现金流/盈利质量））", picks?.long ?? []]
                    ] as [string, Pick[]][]).map(([title, items]) => (
                    <div className="card" key={title}>
                      <h3>{title}</h3>
                      {items.map((p, i) => (
                        <div className="news-item" key={p.symbol}>
                          <b>{i + 1}. <StockLink symbol={p.symbol}>
                            {p.name}</StockLink></b>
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
                               ["量价信号", p.breakdown.volume],
                               ...(p.breakdown.resonance
                                 ? [["板块共振", p.breakdown.resonance]]
                                 : [])] as [string, typeof p.breakdown.market][])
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
                          {p.risk_screen && (
                            <div className="muted">
                              排雷：{p.risk_screen.verdict}
                              {p.risk_screen.penalty
                                ? ` 扣${p.risk_screen.penalty}分` : ""}
                              （{p.risk_screen.reasons.join("；")}
                              {p.risk_screen.report_name
                                ? ` · ${p.risk_screen.report_name}` : ""}）
                            </div>)}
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
                <PicksHistoryPanels />
                {picks && <div className="muted">{picks.disclaimer}</div>}
              </>
  );
}
