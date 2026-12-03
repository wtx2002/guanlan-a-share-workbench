import type { KbEntry } from "../api";

export function KnowledgePage({ cats, cat, setCat, q, setQ, items,
  onSearch }: {
  cats: Record<string, string>; cat: string; setCat: (v: string) => void;
  q: string; setQ: (v: string) => void; items: KbEntry[];
  onSearch: () => void;
}) {
  return (
              <section className="card">
                <h3>交易知识库（110条 · 书籍 / 大鳄 / A股专题 / 风控 / 行为金融 / 人性群体 / 交易心理 / 金融基础 / 财报估值 / 宏观政策 / 制度事件 / 行业框架 / 回测陷阱）</h3>
                <div>
                  <button className={cat === "" ? "active" : ""}
                    onClick={() => setCat("")}>全部</button>
                  {Object.entries(cats).map(([k, v]) => (
                    <button key={k} className={`ml-6${cat === k ? " active" : ""}`}
                      onClick={() => setCat(k)}>{v}</button>
                  ))}
                  <input value={q} onChange={(e) => setQ(e.target.value)}
                    onKeyDown={(e) => e.key === "Enter" &&
                      onSearch()}
                    placeholder="搜索关键词后回车" className="ml-10" />
                </div>
                {items.map((e) => (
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
  );
}
