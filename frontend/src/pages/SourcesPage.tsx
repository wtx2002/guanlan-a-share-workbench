import type { Sources } from "../api";

export function SourcesPage({ data, restoreMsg, onRestore }: {
  data: Sources | null; restoreMsg: string;
  onRestore: (f: File) => void;
}) {
  return (
              <section className="card">
                <h3>数据源状态</h3>
                <div className="muted">
                  行情更新 {data?.market_updated_at ?? "-"} ·
                  新闻更新 {data?.news_updated_at ?? "-"} ·
                  {data?.collecting ? "采集中" : "未采集（非交易时段）"}
                </div>
                <pre>{JSON.stringify(data?.items ?? [], null, 2)}</pre>
                <h3 className="mt-16">在线备份 / 恢复</h3>
                <div className="muted">
                  备份为 SQLite 在线备份文件（含笔记/设置/自选/事件）；
                  恢复会校验文件完整性与表结构，校验不过不执行。
                </div>
                <div className="mt-8">
                  <a href="/api/v1/system/backup">
                    <button>下载备份</button></a>
                  <label className="ml-12">
                    恢复备份：
                    <input type="file" accept=".db" onChange={(e) => { const f = e.target.files?.[0]; if (f) onRestore(f); }} />
                  </label>
                  {restoreMsg && <span className="muted ml-8">
                    {restoreMsg}</span>}
                </div>
              </section>
  );
}
