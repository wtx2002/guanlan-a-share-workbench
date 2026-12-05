import { useCallback, useEffect, useState } from "react";
import { api7, type Calibration, type PositionsReport } from "../api";

const num = (v: number | null | undefined, digits = 2) =>
  v == null ? "无数据" : v.toFixed(digits);

/** 1) Trading-discipline engine: manual positions only. */
export function PositionsPage() {
  const [report, setReport] = useState<PositionsReport | null>(null);
  const [msg, setMsg] = useState("");
  const [form, setForm] = useState({ code: "", shares: "", cost: "",
    stop_loss: "", total_assets: "" });
  const load = useCallback(() => {
    api7.positions().then(setReport)
      .catch((e) => setMsg(`持仓加载失败：${String(e)}`));
  }, []);
  useEffect(load, [load]);
  const set = (k: string, v: string) =>
    setForm((f) => ({ ...f, [k]: v }));
  const submit = async () => {
    try {
      const body: Record<string, unknown> = {
        code: form.code, shares: Number(form.shares),
        cost: Number(form.cost) };
      if (form.stop_loss) body.stop_loss = Number(form.stop_loss);
      if (form.total_assets) {
        body.total_assets = Number(form.total_assets);
      }
      setReport(await api7.addPosition(body));
      setMsg("已录入（手动记录，不连接真实账户）");
    } catch (e) { setMsg(`录入失败：${String(e)}`); }
  };
  return (
    <section className="card">
      <h3>持仓纪律引擎</h3>
      <div className="muted">
        手动录入持仓与总资产；单票&gt;30%警告、&gt;50%强警告、
        破止损线/浮亏&gt;7%提醒（配 webhook 时推送）。
        只提醒不下单。
      </div>
      {msg && <div className="mt-8">{msg}</div>}
      <div className="mt-8">
        <input placeholder="代码如000525" value={form.code}
          onChange={(e) => set("code", e.target.value)} />
        <input placeholder="股数" value={form.shares}
          onChange={(e) => set("shares", e.target.value)} />
        <input placeholder="成本价" value={form.cost}
          onChange={(e) => set("cost", e.target.value)} />
        <input placeholder="止损线(可选)" value={form.stop_loss}
          onChange={(e) => set("stop_loss", e.target.value)} />
        <input placeholder="总资产(元)" value={form.total_assets}
          onChange={(e) => set("total_assets", e.target.value)} />
        <button onClick={submit}>录入持仓</button>
        <button className="ml-8" onClick={load}>刷新</button>
      </div>
      {report && (
        <>
          <div className="mt-8">
            总资产 {report.total_assets_missing ? "未录入（仓位占比无数据）"
              : `${num(report.total_assets)}元`}
            {" · "}持仓市值 {num(report.market_value_total)}元
            {" · "}总仓位 {num(report.position_weight_pct, 1)}%
          </div>
          {report.alerts.map((a, i) => (
            <div key={i} className="down">
              {a.name}({a.code}) {a.text}
            </div>))}
          <table><thead><tr><th>股票</th><th>股数/成本</th>
            <th>现价</th><th>市值</th><th>仓位</th><th>浮盈亏</th>
            <th>距止损</th><th>操作</th></tr></thead>
            <tbody>
              {report.items.map((p) => (
                <tr key={p.id}>
                  <td>{p.name}({p.code})</td>
                  <td>{p.shares} / {num(p.cost)}</td>
                  <td>{p.quote_missing ? "无行情" : num(p.price)}</td>
                  <td>{num(p.market_value)}</td>
                  <td>{num(p.weight_pct, 1)}%</td>
                  <td className={(p.pnl ?? 0) >= 0 ? "up" : "down"}>
                    {num(p.pnl)} ({num(p.pnl_pct, 1)}%)</td>
                  <td>{num(p.stop_distance_pct, 1)}%</td>
                  <td><button onClick={() =>
                    api7.deletePosition(p.id).then(setReport)
                      .catch((e) => setMsg(String(e)))}>删除</button></td>
                </tr>))}
            </tbody></table>
          {!report.items.length &&
            <div className="muted">暂无持仓记录</div>}
          <div className="muted">{report.disclaimer}</div>
        </>)}
    </section>
  );
}

/** 2) Pick win-rate self-calibration by signal dimension. */
export function CalibrationPage() {
  const [data, setData] = useState<Calibration | null>(null);
  const [msg, setMsg] = useState("");
  useEffect(() => {
    api7.calibration().then(setData)
      .catch((e) => setMsg(`校准加载失败：${String(e)}`));
  }, []);
  return (
    <section className="card">
      <h3>选股胜率自校准</h3>
      <div className="muted">
        按行情/新闻/机构/量价四维分段统计1/5/20日胜率与超额；
        权重建议仅供参考，不自动调整。样本不足明示。
      </div>
      {msg && <div className="down">{msg}</div>}
      {data && (
        <>
          <div className="mt-8">
            样本期 {data.dates[0] ?? "-"} 至{" "}
            {data.dates[data.dates.length - 1] ?? "-"} ·{" "}
            {data.cohorts}个选股日 · 状态 {data.status}
          </div>
          {data.suggestions.map((s, i) => (
            <div key={i} className="mt-8">{s.text}</div>))}
          {!data.suggestions.length && (
            <div className="muted mt-8">
              暂无权重调整建议（样本不足或分段差异不显著）
            </div>)}
          <table><thead><tr><th>维度</th><th>期限</th>
            <th>低分段 胜率/超额(n)</th><th>中分段</th>
            <th>高分段</th></tr></thead>
            <tbody>
              {Object.entries(data.dimensions).flatMap(([dim, d]) =>
                Object.entries(d.horizons).map(([h, buckets]) => (
                  <tr key={`${dim}-${h}`}>
                    <td>{d.label}</td><td>{h}日</td>
                    {(["low", "mid", "high"] as const).map((b) => (
                      <td key={b}>
                        {buckets[b].count
                          ? `${num(buckets[b].win_rate_pct, 1)}% / ` +
                            `${num(buckets[b].avg_relative_return_pct)}pp` +
                            ` (${buckets[b].count})`
                          : "无样本"}
                      </td>))}
                  </tr>)))}
            </tbody></table>
          {data.limitations.map((t, i) => (
            <div key={i} className="muted">{t}</div>))}
        </>)}
    </section>
  );
}
