import type { api2 } from "../api";
import { cls, pct } from "../lib/format";
import { CREDIBILITY_LABEL, KIND_LABEL, SOURCE_LABEL } from "../lib/labels";
import { StockLink } from "../components/StockLink";

type Analysis = Awaited<ReturnType<typeof api2.analysis>>;

export function AnalysisPage({ analysis }: { analysis: Analysis | null }) {
  return (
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
                      <StockLink symbol={a.code}>{a.name}{" "}
                        <span className="muted">{a.code}</span></StockLink>
                      <span className={cls(a.pct)}> {pct(a.pct)}</span>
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
  );
}
