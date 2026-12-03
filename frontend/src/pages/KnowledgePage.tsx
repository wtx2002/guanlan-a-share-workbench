import { useEffect, useState } from "react";
import { api2, api6, type KbDocument, type KbEntry } from "../api";

export function KnowledgePage({ cats, cat, setCat, q, setQ, items,
  onSearch }: {
  cats: Record<string, string>; cat: string; setCat: (v: string) => void;
  q: string; setQ: (v: string) => void; items: KbEntry[];
  onSearch: () => void;
}) {
  const [importMsg, setImportMsg] = useState("");
  const [docs, setDocs] = useState<KbDocument[]>([]);
  const [indexVersion, setIndexVersion] = useState<number | null>(null);
  const [docMsg, setDocMsg] = useState("");
  const loadDocs = () => api6.kbDocuments()
    .then((d) => { setDocs(d.items); setIndexVersion(d.index_version); })
    .catch((e) => setDocMsg(`导入文档列表加载失败：${String(e)}`));
  // Imported documents list shows even with no search term (the old
  // page only searched imported chunks when q was non-empty, so a
  // fresh import looked blank).
  useEffect(() => { loadDocs(); }, []);
  async function onImport(file: File) {
    try {
      const isPdf = file.name.toLowerCase().endsWith(".pdf");
      let result;
      if (isPdf) {
        const buf = new Uint8Array(await file.arrayBuffer());
        let bin = "";
        buf.forEach((b) => { bin += String.fromCharCode(b); });
        result = await api2.importKnowledge(file.name, undefined,
          btoa(bin));
      } else {
        result = await api2.importKnowledge(file.name,
          await file.text());
      }
      setImportMsg(`已导入 ${file.name}：${result.chunk_count} 段，` +
        `文档版本 v${result.version}，索引版本 ${result.index_version}`);
      onSearch();
      loadDocs();
    } catch (e) {
      setImportMsg(`导入失败：${String(e)}`);
    }
  }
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
                  <label className="ml-10">
                    导入书籍/文档（md/txt/pdf，存本地库）
                    <input type="file" accept=".md,.markdown,.txt,.pdf"
                      onChange={(e) => {
                        const f = e.target.files?.[0];
                        if (f) void onImport(f);
                      }} />
                  </label>
                  {importMsg && <div className="muted">{importMsg}</div>}
                </div>
                <div className="mt-12">
                  <b>已导入文档（{docs.length}）</b>
                  {indexVersion != null &&
                    <span className="muted"> · 索引版本 {indexVersion}</span>}
                  <button className="ml-8" onClick={async () => {
                    try {
                      const r = await api6.kbReindex();
                      setDocMsg(`索引已重建：版本 ${r.index_version}，` +
                        `${r.chunks} 段`);
                      loadDocs();
                    } catch (e) {
                      setDocMsg(`重建索引失败：${String(e)}`);
                    }
                  }}>重建索引</button>
                  {docMsg && <div className="muted">{docMsg}</div>}
                  {docs.length ? (
                    <table><thead><tr><th>标题</th><th>文件</th>
                      <th>格式</th><th>段数</th><th>文档版本</th>
                      <th>索引版本</th><th>导入时间</th></tr></thead>
                      <tbody>
                        {docs.map((d) => (
                          <tr key={d.id}><td>{d.title}</td>
                            <td className="muted">{d.filename}</td>
                            <td>{d.format}</td><td>{d.chunk_count}</td>
                            <td>v{d.version}</td>
                            <td>{d.index_version}</td>
                            <td className="muted">
                              {typeof d.imported_at === "number"
                                ? new Date(d.imported_at * 1000)
                                    .toLocaleString()
                                : d.imported_at}</td></tr>))}
                      </tbody></table>
                  ) : <div className="muted">
                    暂无导入文档（导入书籍/文档后在此列出）</div>}
                </div>
                {cat === "imported" && !q.trim() && (
                  <div className="muted mt-8">
                    导入文档正文需输入关键词搜索（上方列表为已导入清单）
                  </div>)}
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
                    {e.citation && (
                      <div className="muted">
                        引用：{e.citation.document}
                        {e.citation.chapter
                          ? ` · ${e.citation.chapter}` : ""}
                        {e.citation.page
                          ? ` · 第${e.citation.page}页` : ""}
                        {e.version ? ` · v${e.version}` : ""}
                      </div>)}
                  </div>
                ))}
              </section>
  );
}
