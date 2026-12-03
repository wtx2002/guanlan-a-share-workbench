import { useEffect, useRef, useState } from "react";
import { api, type Quote } from "../api";
import { cls, pct } from "../lib/format";
import { isSearchHotkey } from "../lib/stock";

/** Ctrl+K / "/" global stock search overlay. */
export function GlobalSearch({ onOpen }: {
  onOpen: (symbol: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const [items, setItems] = useState<Quote[]>([]);
  const [msg, setMsg] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (isSearchHotkey({ key: e.key, ctrlKey: e.ctrlKey,
          metaKey: e.metaKey,
          target: e.target as HTMLElement | null })) {
        e.preventDefault();
        setOpen(true);
      } else if (e.key === "Escape") {
        setOpen(false);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  useEffect(() => { if (open) inputRef.current?.focus(); }, [open]);

  async function search() {
    if (!q.trim()) return;
    setMsg("全市场搜索中…");
    try {
      const r = await api.quotes(q.trim());
      setItems(r.items);
      setMsg(r.items.length ? "" : `全市场未找到「${q.trim()}」`);
    } catch (e) { setMsg(`搜索失败：${String(e)}`); }
  }
  if (!open) return null;
  return (
    <div className="search-overlay" onClick={() => setOpen(false)}>
      <div className="search-box" onClick={(e) => e.stopPropagation()}>
        <input ref={inputRef} value={q}
          onChange={(e) => setQ(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && search()}
          placeholder="搜股：代码或名称，回车搜索，Esc关闭" />
        {msg && <div className="muted mt-8">{msg}</div>}
        {items.map((it) => (
          <button key={it.symbol} className="search-result"
            onClick={() => { setOpen(false); onOpen(it.symbol); }}>
            {it.name} <span className="muted">{it.symbol}</span>
            <span className={cls(it.pct)}> {pct(it.pct)}</span>
          </button>))}
      </div>
    </div>
  );
}
