import { useEffect, useState } from "react";
import { api, Board, BoardConstituents, Quote } from "../api";
import { cls, pct, price, yi } from "../lib/format";
import { StockLink } from "./StockLink";

/** Constituent drill-down. Failure is shown explicitly; stale cache
 *  is labelled with its fetch time and error, never passed as live. */
export function BoardConstituentsPanel({ board, onOpenStock, fetcher }: {
  board: Board | null;
  onOpenStock?: (q: Quote) => void;
  fetcher?: (code: string) => Promise<BoardConstituents>;
}) {
  const [data, setData] = useState<BoardConstituents | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!board) { setData(null); setError(""); return; }
    let alive = true;
    setError("");
    (fetcher ?? api.boardConstituents)(board.code)
      .then((d) => alive && setData(d))
      .catch((e) => alive && (setData(null), setError(String(e))));
    return () => { alive = false; };
  }, [board, fetcher]);

  if (!board)
    return <section className="card">
      <h3>板块成分股</h3>
      <div className="muted">点击上方任一板块查看成分股。</div>
    </section>;
  return (
    <section className="card">
      <h3>{board.name} 成分股{data ? `（${data.total}）` : ""}</h3>
      {error && <div className="down">
        成分股数据源失败，未编造数据：{error}</div>}
      {!data && !error && <div className="muted">成分股加载中…</div>}
      {data && (
        <>
          <div className="muted">
            {data.source_note} · 抓取 {data.fetched_at}
            {data.cached && !data.stale ? " · 缓存" : ""}
            {data.stale
              ? ` · 数据源失败，显示陈旧缓存（${data.error ?? ""}）` : ""}
          </div>
          <table><thead><tr><th>股票</th><th>现价</th><th>涨跌幅</th>
            <th>成交额</th></tr></thead>
            <tbody>
              {data.items.map((q) => (
                <tr key={q.symbol} onClick={() => onOpenStock?.(q)}
                  style={{ cursor: onOpenStock ? "pointer" : undefined }}>
                  <td><StockLink symbol={q.symbol}
                      onOpen={onOpenStock ? () => onOpenStock(q) : undefined}>
                    {q.name} <span className="muted">{q.code}</span>
                  </StockLink></td>
                  <td>{price(q.price)}</td>
                  <td className={cls(q.pct)}>{pct(q.pct)}</td>
                  <td>{yi(q.amount)}</td></tr>
              ))}
            </tbody></table>
        </>
      )}
    </section>
  );
}
