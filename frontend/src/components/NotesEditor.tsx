import { useState } from "react";
import { api2, type Note } from "../api";
import { parseTags } from "../lib/stock";
import { StockLink } from "./StockLink";

/** Notes with edit (PATCH), tags and optional bound stock.
 *  `fixedSymbol` binds every note created here to that stock
 *  (stock page); otherwise the symbol field is editable. */
export function NotesEditor({ notes, fixedSymbol, onChanged }: {
  notes: Note[]; fixedSymbol?: string;
  onChanged: () => void;
}) {
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [tags, setTags] = useState("");
  const [symbol, setSymbol] = useState("");
  const [msg, setMsg] = useState("");
  const [editing, setEditing] = useState<number | null>(null);
  const [edit, setEdit] = useState({ title: "", body: "", tags: "",
    symbol: "" });

  async function create() {
    try {
      await api2.addNote(title, body, parseTags(tags),
        fixedSymbol ?? symbol.trim().toLowerCase());
      setTitle(""); setBody(""); setTags(""); setSymbol("");
      setMsg("笔记已保存");
      onChanged();
    } catch (e) { setMsg(`保存失败：${String(e)}`); }
  }
  async function saveEdit(id: number) {
    try {
      await api2.patchNote(id, { title: edit.title, body: edit.body,
        tags: parseTags(edit.tags),
        symbol: fixedSymbol ?? edit.symbol.trim().toLowerCase() });
      setEditing(null);
      onChanged();
    } catch (e) { setMsg(`编辑保存失败：${String(e)}`); }
  }

  return (
    <div>
      <input value={title} onChange={(e) => setTitle(e.target.value)}
        placeholder="标题" className="input-full" />
      <textarea value={body} onChange={(e) => setBody(e.target.value)}
        placeholder="记录计划、证伪条件、复盘……" rows={4} />
      <input value={tags} onChange={(e) => setTags(e.target.value)}
        placeholder="标签（逗号分隔）" className="input-full" />
      {!fixedSymbol && (
        <input value={symbol}
          onChange={(e) => setSymbol(e.target.value)}
          placeholder="绑定股票 symbol（可空，如 sh600519）"
          className="input-full" />)}
      <button className="mt-8" onClick={create}>保存笔记</button>
      {msg && <span className="muted ml-8">{msg}</span>}
      {!notes.length && <div className="muted mt-8">暂无笔记</div>}
      {notes.map((n) => (
        <div className="news-item" key={n.id}>
          <b>{n.title}</b>
          <span className="muted">
            {" "}{new Date(n.ts * 1000).toLocaleString()}</span>
          {n.symbol && <span className="muted"> · 绑定{" "}
            <StockLink symbol={n.symbol}>{n.symbol}</StockLink></span>}
          <div>{(n.tags ?? []).map((t) =>
            <span className="tag" key={t}>{t}</span>)}</div>
          <div className="pre-wrap">{n.body}</div>
          <button className="mt-8" onClick={() => {
            setEditing(n.id);
            setEdit({ title: n.title, body: n.body,
              tags: (n.tags ?? []).join(","), symbol: n.symbol ?? "" });
          }}>编辑</button>
          <button className="mt-8 ml-8" onClick={async () => {
            await api2.deleteNote(n.id).catch(() => {});
            onChanged();
          }}>删除</button>
          {editing === n.id && (
            <div className="mt-8">
              <input value={edit.title} className="input-full"
                onChange={(e) => setEdit({ ...edit,
                  title: e.target.value })} placeholder="标题" />
              <textarea value={edit.body} rows={4}
                onChange={(e) => setEdit({ ...edit,
                  body: e.target.value })} placeholder="正文" />
              <input value={edit.tags} className="input-full"
                onChange={(e) => setEdit({ ...edit,
                  tags: e.target.value })}
                placeholder="标签（逗号分隔）" />
              {!fixedSymbol && (
                <input value={edit.symbol} className="input-full"
                  onChange={(e) => setEdit({ ...edit,
                    symbol: e.target.value })}
                  placeholder="绑定股票 symbol（可空）" />)}
              <button onClick={() => saveEdit(n.id)}>保存修改</button>
              <button className="ml-8"
                onClick={() => setEditing(null)}>取消</button>
            </div>)}
        </div>))}
    </div>
  );
}
