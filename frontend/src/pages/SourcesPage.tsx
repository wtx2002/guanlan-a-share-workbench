import { useEffect, useState } from "react";
import { api6, type Acceptance, type ArchiveRow, type Selftest,
  type Sources } from "../api";

/** Structured ops page: source health table + selftest + intraday
 *  acceptance + evidence-archive hash verification (no raw JSON). */
function fmtBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

export function SourcesPage({ data, restoreMsg, onRestore }: {
  data: Sources | null; restoreMsg: string;
  onRestore: (f: File) => void | Promise<void>;
}) {
  // 选文件只暂存待确认，不立即提交：恢复会覆盖当前数据库，
  // 必须二次确认；取消则零写入。后端暂无恢复预览接口，
  // 这里只展示本地文件信息，不冒充服务端预览。
  const [pendingRestore, setPendingRestore] = useState<File | null>(null);
  const [restoring, setRestoring] = useState(false);
  const [selftest, setSelftest] = useState<Selftest | null>(null);
  const [acceptance, setAcceptance] = useState<Acceptance | null>(null);
  const [acceptDate, setAcceptDate] = useState("");
  const [archive, setArchive] = useState<ArchiveRow[]>([]);
  const [archiveSymbol, setArchiveSymbol] = useState("");
  const [verified, setVerified] = useState<Record<number, boolean>>({});
  const [msg, setMsg] = useState("");

  const loadArchive = (symbol = archiveSymbol) =>
    api6.archiveList(symbol).then((d) => setArchive(d.items))
      .catch((e) => setMsg(`留档列表加载失败：${String(e)}`));
  useEffect(() => {
    api6.selftest().then(setSelftest)
      .catch((e) => setMsg(`自检加载失败：${String(e)}`));
    api6.acceptance().then(setAcceptance)
      .catch((e) => setMsg(`验收加载失败：${String(e)}`));
    loadArchive("");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <>
      <section className="card">
        <h3>数据源状态</h3>
        <div className="muted">
          行情更新 {data?.market_updated_at ?? "-"} ·
          新闻更新 {data?.news_updated_at ?? "-"} ·
          {data?.collecting ? "采集中" : "未采集（非交易时段）"}
          {data?.collector_role ? ` · 角色 ${data.collector_role}` : ""}
        </div>
        {msg && <div className="down">{msg}</div>}
        {data?.items.length ? (
          <table><thead><tr><th>数据源</th><th>状态</th>
            <th>最近成功</th><th>延迟</th><th>最近错误</th></tr></thead>
            <tbody>
              {data.items.map((r) => (
                <tr key={r.source}><td>{r.source}</td>
                  <td className={r.ok ? "up" : "down"}>
                    {r.ok ? "正常" : "异常"}</td>
                  <td className="muted">{r.last_success ?? "-"}</td>
                  <td>{r.latency_ms != null ? `${r.latency_ms}ms` : "-"}</td>
                  <td className="muted">{r.last_error ?? "-"}</td></tr>))}
            </tbody></table>
        ) : <div className="muted">暂无数据源健康记录</div>}
      </section>

      <section className="card">
        <h3>系统自检（selftest）</h3>
        <button onClick={() => api6.selftest().then(setSelftest)
          .catch((e) => setMsg(String(e)))}>重新自检</button>
        {selftest ? (
          <>
            <div className={selftest.ok ? "up mt-8" : "down mt-8"}>
              {selftest.ok ? "全部通过" : "存在异常"} · {selftest.checked_at}
            </div>
            <table><tbody>
              {selftest.checks.map((c) => (
                <tr key={c.name}><td>{c.name}</td>
                  <td className={c.ok ? "up" : "down"}>
                    {c.ok ? "通过" : "异常"}</td>
                  <td className="muted">{c.detail}</td></tr>))}
            </tbody></table>
          </>) : <div className="muted">自检加载中…</div>}
      </section>

      <section className="card">
        <h3>盘中采集验收（acceptance）</h3>
        <input type="date" value={acceptDate}
          onChange={(e) => setAcceptDate(e.target.value)} />
        <button className="ml-8" onClick={() =>
          api6.acceptance(acceptDate).then(setAcceptance)
            .catch((e) => setMsg(String(e)))}>查询</button>
        {acceptance ? (
          acceptance.status !== "ok" ? (
            <div className="muted mt-8">
              {acceptance.date} 无采集轮次记录（insufficient_data，
              不宣称该日已完整运行）
              {acceptance.is_trading_day ? "" : " · 非交易日"}
            </div>
          ) : (
            <table className="mt-8"><tbody>
              <tr><td>日期</td><td>{acceptance.date}
                {acceptance.is_trading_day ? "（交易日）" : "（非交易日）"}
                </td>
                <td>期望轮次</td><td>{acceptance.expected_rounds}
                  （间隔{acceptance.interval_secs}s）</td></tr>
              <tr><td>实际/成功/失败</td>
                <td>{acceptance.rounds_attempted}/
                  {acceptance.rounds_ok}/{acceptance.rounds_failed}</td>
                <td>完整率</td>
                <td>{acceptance.completeness_rate == null ? "缺失"
                  : `${(acceptance.completeness_rate * 100).toFixed(1)}%`}
                  {acceptance.success_rate != null
                    ? ` · 成功率${(acceptance.success_rate * 100)
                        .toFixed(1)}%` : ""}</td></tr>
              <tr><td>行情延迟 p50/p95/max</td>
                <td>{acceptance.quote_lag_secs.p50 ?? "-"}/
                  {acceptance.quote_lag_secs.p95 ?? "-"}/
                  {acceptance.quote_lag_secs.max ?? "-"}s
                  （{acceptance.quote_lag_secs.samples}样本）</td>
                <td>轮次耗时 p50/p95</td>
                <td>{acceptance.duration_ms.p50 ?? "-"}/
                  {acceptance.duration_ms.p95 ?? "-"}ms</td></tr>
              <tr><td>分页回退</td>
                <td>{acceptance.paginated_fallback_count} 次
                  {acceptance.fallback_reasons.length
                    ? `（${acceptance.fallback_reasons.join("；")}）` : ""}
                </td>
                <td>同场次最大间隔</td>
                <td>{acceptance.max_gap_secs_same_session ?? "-"}s
                  · 超60s {acceptance.gaps_over_60s} 次</td></tr>
              <tr><td>午间恢复</td>
                <td>{acceptance.lunch_resume.first_ok_at ?? "缺失"}
                  {acceptance.lunch_resume.delay_secs_after_1300 != null
                    ? `（13:00后${acceptance.lunch_resume
                        .delay_secs_after_1300}s）` : ""}</td>
                <td>熔断/自愈</td>
                <td>{acceptance.resilience
                  ? `熔断拒绝${acceptance.resilience.circuit_open_rounds}轮 · 回退${acceptance.resilience.fallback_rounds}轮 · 最长失败连串${acceptance.resilience.longest_failure_streak}轮 · 恢复${acceptance.resilience.recovery_count}次${acceptance.resilience.unrecovered_at_day_end ? " · 日终未恢复" : ""} · 结论${acceptance.verdict ?? "-"}`
                  : "-"}</td></tr>
              <tr><td>样本积累</td>
                <td colSpan={3}>{acceptance.sample_progress
                  ? `选股快照${acceptance.sample_progress.picks_snapshot_days}日 · 情绪温度${acceptance.sample_progress.sentiment_days}日 · 已平仓${acceptance.sample_progress.closed_positions}笔 · 进度${acceptance.sample_progress.accumulated_days}/${acceptance.sample_progress.target_days}个交易日（${acceptance.sample_progress.note}）`
                  : "-"}</td></tr>
              <tr><td>错误</td>
                <td className="muted">
                  {acceptance.errors.length
                    ? acceptance.errors.join("；") : "无"}</td></tr>
            </tbody></table>
          )) : <div className="muted">验收加载中…</div>}
        {acceptance && <div className="muted mt-8">{acceptance.method}</div>}
      </section>

      <section className="card">
        <h3>研报留档核验（archive）</h3>
        <input value={archiveSymbol}
          onChange={(e) => setArchiveSymbol(e.target.value)}
          placeholder="按 symbol 过滤（可空，如 sh600519）" />
        <button className="ml-8" onClick={() => loadArchive()}>
          查询留档</button>
        {archive.length ? (
          <table><thead><tr><th>ID</th><th>类型</th><th>股票</th>
            <th>研究时点</th><th>证据哈希</th><th>核验</th></tr></thead>
            <tbody>
              {archive.map((r) => (
                <tr key={r.archive_id}><td>{r.archive_id}</td>
                  <td>{r.kind}</td><td>{r.symbol || "-"}</td>
                  <td className="muted">{r.research_as_of}</td>
                  <td className="muted">
                    {r.evidence_hash.slice(0, 12)}…</td>
                  <td>{verified[r.archive_id] == null ? (
                    <button onClick={async () => {
                      try {
                        const d = await api6.archiveGet(r.archive_id);
                        setVerified((v) => ({ ...v,
                          [r.archive_id]: !!d.hash_verified }));
                      } catch (e) { setMsg(String(e)); }
                    }}>核验哈希</button>
                  ) : verified[r.archive_id]
                    ? <span className="up">哈希一致</span>
                    : <span className="down">哈希不一致</span>}</td></tr>))}
            </tbody></table>
        ) : <div className="muted">暂无留档记录</div>}
      </section>

      <section className="card">
        <h3>在线备份 / 恢复</h3>
        <div className="muted">
          备份为 SQLite 在线备份文件（含笔记/设置/自选/事件）；
          恢复会校验文件完整性与表结构，校验不过不执行。
        </div>
        <div className="mt-8">
          <a href="/api/v1/system/backup"><button>下载备份</button></a>
          <label className="ml-12">
            恢复备份：
            <input type="file" accept=".db" onChange={(e) => {
              const f = e.target.files?.[0];
              // 清空 value，取消后重选同一文件也能再次触发。
              e.target.value = "";
              if (f) setPendingRestore(f);
            }} />
          </label>
          {restoreMsg && <span className="muted ml-8">{restoreMsg}</span>}
        </div>
        {pendingRestore && (
          <div className="mt-8" role="alert">
            <div>
              待恢复文件：{pendingRestore.name} ·{" "}
              {fmtBytes(pendingRestore.size)} · 修改于{" "}
              {new Date(pendingRestore.lastModified).toLocaleString()}
            </div>
            <div className="muted">
              尚未上传。后端暂无恢复预览接口，确认后才会提交并由
              服务端校验完整性与表结构；校验通过将覆盖当前数据库
              （笔记/设置/自选/事件）。取消则不做任何写入。
            </div>
            <button className="mt-8" disabled={restoring}
              onClick={async () => {
                setRestoring(true);
                try { await onRestore(pendingRestore); }
                finally {
                  setRestoring(false);
                  setPendingRestore(null);
                }
              }}>确认恢复</button>
            <button className="ml-8" disabled={restoring}
              onClick={() => setPendingRestore(null)}>取消</button>
          </div>
        )}
      </section>
    </>
  );
}
