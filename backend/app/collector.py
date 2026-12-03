"""Background collectors.

Market every 15s, news every 30s, only Mon-Fri 09:30-11:30 / 13:00-15:00
Asia/Shanghai (lunch break paused), unless GUANLAN_FORCE_COLLECT=1.
Failures back off exponentially; one bad source never kills the loop.
Broad excepts here are deliberate (collector must survive any source
failure) and are logged / recorded in source_health, never silent.
"""
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from zoneinfo import ZoneInfo

from . import config, database
from .services import events as event_bus
from .services.anomaly import detect
from .services import alerts as price_alerts
from .sources import news as news_src
from .sources import sina

logger = logging.getLogger(__name__)

TZ = ZoneInfo("Asia/Shanghai")


def in_trading_window(dt):
    if dt.weekday() >= 5:
        return False
    secs = dt.hour * 3600 + dt.minute * 60 + dt.second
    return (9 * 3600 + 30 * 60 <= secs <= 11 * 3600 + 30 * 60
            or 13 * 3600 <= secs <= 15 * 3600)


def in_collect_window(dt):
    """Trading window plus a 2-minute grace after each session close.

    The last scheduled round can start before 11:30/15:00 and finish
    with pre-close ticks; without the grace the stored snapshot misses
    the final minute of trading (observed 2026-12-03: snapshot stuck
    at 11:29:35). The grace lets one post-close round capture the
    final 11:30/15:00 ticks, then collection pauses as before.
    """
    if dt.weekday() >= 5:
        return False
    secs = dt.hour * 3600 + dt.minute * 60 + dt.second
    return (9 * 3600 + 30 * 60 <= secs <= 11 * 3600 + 32 * 60
            or 13 * 3600 <= secs <= 15 * 3600 + 2 * 60)


class Collector:
    def __init__(self, state):
        self.state = state
        self.history = []       # (ts, stocks, sectors) rolling ~4 minutes
        self.alerts = {}        # loaded from DB in start() (persisted)
        self._stop = threading.Event()
        self._last_minute = None

    def start(self):
        try:
            self.alerts = database.load_cooldowns()
        except Exception:
            logger.warning("cooldown load failed", exc_info=True)
            self.alerts = {}
        threading.Thread(target=self._market_loop, daemon=True).start()
        threading.Thread(target=self._news_loop, daemon=True).start()

    def stop(self):
        self._stop.set()

    def _gate(self):
        return config.FORCE_COLLECT or in_collect_window(datetime.now(TZ))

    def _market_loop(self):
        fails = 0
        while not self._stop.is_set():
            if not self._gate():
                self.state.collecting = False
                self._stop.wait(20)
                continue
            started = time.time()
            try:
                self._collect_market()
                fails = 0
                database.save_health("sina_market", True, int(time.time()),
                                     latency_ms=int((time.time() - started) * 1000))
            except Exception as e:
                fails += 1
                database.save_health("sina_market", False, int(time.time()),
                                     error=f"{type(e).__name__}: {e}")
            wait = config.MARKET_INTERVAL
            if fails:
                wait = min(300, config.MARKET_INTERVAL * (2 ** min(fails, 4)))
            self._stop.wait(max(1, wait - (time.time() - started)))

    def _collect_market(self):
        now_ts = int(time.time())
        _pool = ThreadPoolExecutor(max_workers=2)
        _f_sec = _pool.submit(sina.fetch_sectors)
        _f_idx = _pool.submit(sina.fetch_indices)
        symbols, cache_ts = database.load_symbols()
        rows = []
        if symbols and now_ts - cache_ts <= 36 * 3600:
            try:
                rows = sina.fetch_quotes_batch(symbols)
            except Exception:
                logger.warning("batch quotes failed, paginated fallback", exc_info=True)
                rows = []
        if len(rows) < 3000:  # fallback: paginated full listing
            rows = sina.fetch_symbol_list("hs_a")
            if len(rows) >= 3000:
                database.save_symbols(rows, now_ts)
        if len(rows) < 3000:
            raise RuntimeError(f"only {len(rows)} quotes fetched")
        # Sectors/indices were started before the quote batches, so a
        # round costs roughly the slowest single call (~3s measured).
        try:
            industry, concept = _f_sec.result()
            try:
                indices = _f_idx.result()
            except Exception:
                logger.warning("index fetch failed, keep last", exc_info=True)
                indices = self.state.indices
        finally:
            _pool.shutdown(wait=False)
        sectors = {**industry, **concept}
        stocks = {r["code"]: r for r in rows}

        # Compare against the snapshot closest to 3 minutes old (not the
        # oldest kept, which would stretch the window to ~7 minutes).
        compare = None
        candidates = [(abs((now_ts - ts) - 180), old_stocks, old_sectors)
                      for ts, old_stocks, old_sectors in self.history
                      if now_ts - ts >= 150]
        if candidates:
            _, old_stocks, old_sectors = min(candidates,
                                             key=lambda c: c[0])
            compare = (old_stocks, old_sectors)
        events = []
        if compare:
            downside = bool(database.get_setting("downside_anomaly", False))
            events, self.alerts = detect(
                compare[0], stocks, compare[1], sectors,
                self.alerts, now_ts, downside=downside)
            for ev in events:
                database.save_anomaly(now_ts, ev)
            if events:
                database.save_cooldowns(self.alerts)
        self.history.append((now_ts, stocks, sectors))
        self.history = [h for h in self.history if now_ts - h[0] <= 420][-17:]

        with self.state.lock:
            self.state.stocks = stocks
            self.state.sectors = sectors
            self.state.indices = indices
            self.state.anomalies = (events + self.state.anomalies)[:100]
            self.state.updated_at = datetime.now(TZ).isoformat()
            self.state.collecting = True
            summary = self.state.summary()
        minute = datetime.now(TZ).strftime("%Y-%m-%d %H:%M")
        if minute != self._last_minute:
            self._last_minute = minute
            database.save_minute_aggregate(minute, summary)
        database.save_state("market_summary", {
            **summary, "updated_at": self.state.updated_at,
            "indices": indices})
        # 价格预警：每轮报价后评估触发（只提醒不下单），失败不拖垮采集。
        try:
            for alert in price_alerts.evaluate(stocks, now_ts=now_ts):
                event_bus.publish("alert", alert)
        except Exception:
            logger.warning("price alert evaluate failed", exc_info=True)
        event_bus.publish("market", {
            "updated_at": self.state.updated_at, **summary,
            "indices": indices})
        for ev in events:
            event_bus.publish("anomaly", ev)

    def _news_loop(self):
        fails = 0
        while not self._stop.is_set():
            if not self._gate():
                self._stop.wait(20)
                continue
            started = time.time()
            try:
                items, errors = news_src.fetch_all_news()
                now_ts = int(time.time())
                for it in items:
                    database.save_news(now_ts, it)
                with self.state.lock:
                    known = {n["hash"] for n in self.state.news}
                    merged = ([n for n in items if n["hash"] not in known]
                              + self.state.news)
                    # New batches can contain older items (e.g. 互动易
                    # replies from previous days); keep strict time order.
                    merged.sort(key=lambda n: n.get("time", ""),
                                reverse=True)
                    self.state.news = merged[:100]
                    self.state.news_updated_at = datetime.now(TZ).isoformat()
                for it in items:
                    event_bus.publish("news", it)
                database.save_health(
                    "news", not errors, now_ts,
                    error="; ".join(f"{k}:{v}" for k, v in errors.items()),
                    latency_ms=int((time.time() - started) * 1000))
                # Back off only when every source failed; one permanently
                # down source must not stretch the poll interval to 5 min.
                fails = 0 if items or len(errors) < 7 else fails + 1
            except Exception as e:
                fails += 1
                database.save_health("news", False, int(time.time()),
                                     error=f"{type(e).__name__}: {e}")
            wait = config.NEWS_INTERVAL
            if fails:
                wait = min(300, config.NEWS_INTERVAL * (2 ** min(fails, 4)))
            self._stop.wait(max(1, wait - (time.time() - started)))
