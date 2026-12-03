import type { Board } from "../api";
import { cls, pct, yi } from "../lib/format";
import { StockLink } from "./StockLink";

export function BoardTable({ title, items, selected, onSelect }: {
  title: string; items: Board[]; selected?: string;
  onSelect?: (b: Board) => void;
}) {
  return (
    <div className="card">
      <h3>{title}（{items.length}）</h3>
      <div className="muted">点击板块查看成分股下钻</div>
      <table><thead><tr><th>板块</th><th>涨跌幅</th>
        <th>成交额</th><th>龙头</th></tr></thead>
        <tbody>
          {items.map((b) => (
            <tr key={b.code} onClick={() => onSelect?.(b)}
              style={{ cursor: onSelect ? "pointer" : undefined,
                fontWeight: selected === b.code ? "bold" : undefined }}>
              <td>{b.name}</td>
              <td className={cls(b.pct)}>{pct(b.pct)}</td>
              <td>{yi(b.amount)}</td>
              <td onClick={(e) => e.stopPropagation()}>
                <StockLink symbol={b.leader_symbol}>{b.leader}</StockLink>
                {" "}<span className={cls(b.leader_pct)}>
                {pct(b.leader_pct)}</span></td></tr>
          ))}
        </tbody></table>
      {!items.length && <div className="muted">暂无板块数据（非交易时段未采集）</div>}
    </div>
  );
}
