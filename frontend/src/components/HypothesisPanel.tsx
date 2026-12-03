import { useEffect, useState } from "react";
import { api6, type Hypothesis } from "../api";

const STATUS_LABEL: Record<string, string> = {
  open: "进行中", confirmed: "已确认", refuted: "已证伪",
  inconclusive: "无结论", closed: "已关闭",
};

/** Per-stock research hypothesis cards: create / confirm / refute /
 *  edit / delete against /api/v1/research/hypotheses. */
export function HypothesisPanel({ symbol }: { symbol: string }) {
  const [items, setItems] = useState<Hypothesis[]>([]);
  const [statuses, setStatuses] = useState<string[]>([]);
  const [msg, setMsg] = useState("");
  const [form, setForm] = useState({ hypothesis: "",
    confirm_conditions: "", refute_conditions: "" });
  const [editing, setEditing] = useState<number | null>(null);
  const [editForm, setEditForm] = useState({ hypothesis: "",
    confirm_conditions: "", refute_conditions: "", outcome: "",
    status: "open" });

  const reload = () => api6.hypotheses(symbol)
    .then((d) => { setItems(d.items); setStatuses(d.statuses); })
    .catch((e) => setMsg(`假设加载失败：${String(e)}`));
  useEffect(() => { setItems([]); reload(); /* eslint-disable-next-line */ },
    [symbol]);

  async function create() {
    if (!form.hypothesis.trim()) { setMsg("假设正文不能为空"); return; }
    try {
      await api6.createHypothesis({ symbol, ...form });
      setForm({ hypothesis: "", confirm_conditions: "",
        refute_conditions: "" });
      setMsg("假设已创建");
      reload();
    } catch (e) { setMsg(`创建失败：${String(e)}`); }
  }
  async function patch(id: number, body: Record<string, unknown>) {
    try { await api6.patchHypothesis(id, body); reload(); }
    catch (e) { setMsg(`更新失败：${String(e)}`); }
  }

  return (
    <div className="mt-16">
      <h4>研究假设卡片（确认/证伪闭环）</h4>
      {msg && <div className="muted">{msg}</div>}
      <input value={form.hypothesis} className="input-full"
        onChange={(e) => setForm({ ...form, hypothesis: e.target.value })}
        placeholder="假设：如 放量突破20日区间后回踩不破" />
      <input value={form.confirm_conditions} className="input-full"
        onChange={(e) => setForm({ ...form,
          confirm_conditions: e.target.value })}
        placeholder="确认条件" />
      <input value={form.refute_conditions} className="input-full"
        onChange={(e) => setForm({ ...form,
          refute_conditions: e.target.value })}
        placeholder="证伪条件" />
      <button onClick={create}>新建假设</button>
      {!items.length && <div className="muted mt-8">该股暂无研究假设</div>}
      {items.map((h) => (
        <div className="news-item" key={h.id}>
          <span className="tag">{STATUS_LABEL[h.status] ?? h.status}</span>
          <b>{h.hypothesis}</b>
          {h.confirm_conditions &&
            <div className="muted">确认：{h.confirm_conditions}</div>}
          {h.refute_conditions &&
            <div className="muted">证伪：{h.refute_conditions}</div>}
          {h.outcome && <div className="muted">结果：{h.outcome}</div>}
          <div className="mt-8">
            <button onClick={() => patch(h.id, { status: "confirmed" })}>
              确认</button>
            <button className="ml-8"
              onClick={() => patch(h.id, { status: "refuted" })}>
              证伪</button>
            <button className="ml-8" onClick={() => {
              setEditing(h.id);
              setEditForm({ hypothesis: h.hypothesis,
                confirm_conditions: h.confirm_conditions,
                refute_conditions: h.refute_conditions,
                outcome: h.outcome, status: h.status });
            }}>编辑</button>
            <button className="ml-8" onClick={async () => {
              await api6.deleteHypothesis(h.id).catch(() => {});
              reload();
            }}>删除</button>
          </div>
          {editing === h.id && (
            <div className="mt-8">
              <input value={editForm.hypothesis} className="input-full"
                onChange={(e) => setEditForm({ ...editForm,
                  hypothesis: e.target.value })} placeholder="假设" />
              <input value={editForm.confirm_conditions}
                className="input-full"
                onChange={(e) => setEditForm({ ...editForm,
                  confirm_conditions: e.target.value })}
                placeholder="确认条件" />
              <input value={editForm.refute_conditions}
                className="input-full"
                onChange={(e) => setEditForm({ ...editForm,
                  refute_conditions: e.target.value })}
                placeholder="证伪条件" />
              <input value={editForm.outcome} className="input-full"
                onChange={(e) => setEditForm({ ...editForm,
                  outcome: e.target.value })} placeholder="结果" />
              <select value={editForm.status}
                onChange={(e) => setEditForm({ ...editForm,
                  status: e.target.value })}>
                {(statuses.length ? statuses
                  : Object.keys(STATUS_LABEL)).map((s) =>
                  <option key={s} value={s}>
                    {STATUS_LABEL[s] ?? s}</option>)}
              </select>
              <button className="ml-8" onClick={async () => {
                await patch(h.id, { ...editForm });
                setEditing(null);
              }}>保存</button>
              <button className="ml-8"
                onClick={() => setEditing(null)}>取消</button>
            </div>)}
        </div>))}
    </div>
  );
}
