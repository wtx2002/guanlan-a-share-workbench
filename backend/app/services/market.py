"""In-memory market state + summary computation."""
import statistics
import threading

from .anomaly import is_limit_up


class MarketState:
    def __init__(self):
        self.lock = threading.Lock()
        self.stocks = {}        # code -> quote
        self.sectors = {}       # code -> sector
        self.indices = []
        self.anomalies = []     # newest first, capped
        self.news = []          # newest first, capped
        self.updated_at = None
        self.news_updated_at = None
        self.collecting = False
        # Multi-worker: "collector" | "readonly" | "disabled".
        # Read-only workers hold no quote snapshot; summary_override is
        # the collector's persisted summary reloaded from SQLite.
        self.collector_role = "disabled"
        self.summary_override = None
        # PR1 snapshot contract metadata for the published snapshot.
        self.snapshot = None        # validation report dict
        self.quote_time = None      # source tick time (not collect time)
        self.collected_at = None
        self.trading_phase = None
        self.sector_status = "unknown"  # ok | degraded | unknown
        self.last_rejected = None   # last rejected snapshot report

    def summary(self):
        # A handful of on-demand searched stocks is not the market:
        # keep the persisted full-market summary until a real
        # full-market snapshot (>=3000 stocks) is published.
        if len(self.stocks) < 3000 and self.summary_override:
            return dict(self.summary_override)
        valid = [s for s in self.stocks.values() if s["price"] > 0]
        up = sum(1 for s in valid if s["pct"] > 0)
        down = sum(1 for s in valid if s["pct"] < 0)
        return {
            "stock_count": len(self.stocks), "valid_count": len(valid),
            "up": up, "down": down, "flat": len(valid) - up - down,
            "total_amount": sum(s["amount"] for s in valid),
            "median_pct": round(statistics.median(
                [s["pct"] for s in valid]), 2) if valid else 0,
            # Board-aware: 20cm/30cm boards are not limit-up at +9.5%,
            # ST boards are limit-up near +5%.
            "limit_up": sum(1 for s in valid if is_limit_up(s)),
        }
