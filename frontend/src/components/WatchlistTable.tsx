import type { WatchItem } from "../api";
import { cls, pct, price } from "../lib/format";
import { watchDisplayName } from "../lib/watchlist";

export function WatchlistTable({ watch, onRemove, onOpen }: {
  watch: WatchItem[]; onRemove?: (symbol: string) => void;
  onOpen?: (code: string) => void;
}) {
  if (!watch.length) return null;
  return (
    <section className="card">
      <h3>自选股</h3>
      <table><tbody>
        {watch.map((w) => (
          <tr key={w.symbol}>
            <td onClick={() => onOpen?.(w.code)}
              style={onOpen ? { cursor: "pointer" } : undefined}>
              {watchDisplayName(w)} <span className="muted">{w.code}</span></td>
            <td>{price(w.quote?.price)}</td>
            <td className={w.quote ? cls(w.quote.pct) : ""}>
              {w.quote ? pct(w.quote.pct) : "无快照"}</td>
            <td>{onRemove &&
              <button onClick={() => onRemove(w.symbol)}>移除</button>}</td>
          </tr>))}
      </tbody></table>
    </section>
  );
}
