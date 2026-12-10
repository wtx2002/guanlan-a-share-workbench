"""Shared runtime state: market snapshot, collector, locks.

Route modules (app.api.*) and main.lifespan share these singletons;
tests monkeypatch through app.main re-exports."""
import logging

from . import config, database
from .collector import Collector
from .services.collector_lock import CollectorLock
from .services.market import MarketState

logger = logging.getLogger(__name__)

state = MarketState()
collector = Collector(state)
collector_lock = CollectorLock(config.COLLECTOR_LOCK_PATH)
readonly_stop = None  # threading.Event for the DB refresher


def apply_saved_summary(saved):
    if not saved:
        return
    state.indices = saved.get("indices") or state.indices
    state.updated_at = saved.get("updated_at") or state.updated_at
    # 摘要显式带 quote_time/collected_at（含 None）时以摘要为准，
    # 不能用 or 把旧时间留下冒充当前源报价时间。
    if "quote_time" in saved:
        state.quote_time = saved.get("quote_time")
    if "collected_at" in saved:
        state.collected_at = saved.get("collected_at")
    state.summary_override = {
        k: saved[k] for k in ("stock_count", "valid_count", "up", "down",
                              "flat", "total_amount", "median_pct",
                              "limit_up") if k in saved}


def readonly_refresher(stop):
    """Read-only worker: reload collector-persisted state from SQLite.

    Full quote/sector snapshots stay in the collector's memory, so
    boards/quotes lists are empty here; overview summary, anomalies
    and news stay current via the DB. Frontend polling is the SSE
    fallback on this worker (its SSE stream only sends hello/heartbeat
    plus periodic market summaries)."""
    while not stop.wait(5):
        try:
            anomalies = database.today_anomalies(100)
            news = sorted(database.recent("news_events", 100),
                          key=lambda n: n.get("time", ""), reverse=True)
            saved = database.load_state("market_summary")
            with state.lock:
                state.anomalies = anomalies
                state.news = news
                apply_saved_summary(saved)
        except Exception:
            # Keep last known state; health endpoint shows role.
            logger.warning("readonly refresh failed", exc_info=True)
