import type { ReactNode } from "react";
import { stockHash } from "../lib/stock";

/** Whole-site stock click target: a real deep link to
 *  #/stock/{symbol} (middle-click / copy link work too). */
export function StockLink({ symbol, children, onOpen }: {
  symbol: string; children: ReactNode;
  onOpen?: (symbol: string) => void;
}) {
  const hash = stockHash(symbol);
  if (hash === "#/stock") return <>{children}</>;
  return (
    <a className="stock-link" href={hash}
      onClick={onOpen ? (e) => { e.preventDefault(); onOpen(symbol); }
        : undefined}>
      {children}
    </a>
  );
}
