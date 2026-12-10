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

from . import config, database, resilience
from .resilience import default_registry
from .services import (
    acceptance,
    ai_analysis,
    auction,
    briefing,
    discipline,
    picks_history,
    sentiment,
    trading_calendar,
    webhook,
)
from .services import alerts as price_alerts
from .services import events as event_bus
from .services import snapshot as snap
from .services.anomaly import detect
from .sources import news as news_src
from .sources import sina

logger = logging.getLogger(__name__)

TZ = ZoneInfo("Asia/Shanghai")


def in_trading_window(dt):
    if not trading_calendar.is_trading_day(dt):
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
    if not trading_calendar.is_trading_day(dt):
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
        self._last_snapshot_minute = None
        self._last_snapshot_id = None
        self._round = None  # acceptance metrics of current round
        self._last_prune_date = None

    def _prune_expired_daily(self):
        """TTL cleanup (Phase 3): once per calendar day; failure
        never blocks collection."""
        today = datetime.now(TZ).date().isoformat()
        if self._last_prune_date == today:
            return
        self._last_prune_date = today
        try:
            database.prune_expired()
        except Exception:
            logger.warning("retention prune failed", exc_info=True)

    def start(self):
        self._prune_expired_daily()
        try:
            self.alerts = database.load_cooldowns()
        except Exception:
            logger.warning("cooldown load failed", exc_info=True)
            self.alerts = {}
        threading.Thread(target=self._market_loop, daemon=True).start()
        threading.Thread(target=self._news_loop, daemon=True).start()
        threading.Thread(target=self._briefing_loop,
                         daemon=True).start()
        threading.Thread(target=self._auction_loop,
                         daemon=True).start()

    def _daily_validation(self, now=None):
        """Post-close sample accumulation (trading days, from
        15:10): persist today's picks snapshot once (if the day
        has none yet and the collector snapshot is today's) and
        the acceptance daily report. Sentiment already records
        intraday each minute; closed-position attribution is
        stored on close. Failures are logged, never fatal."""
        now = now or datetime.now(TZ)
        if not trading_calendar.is_trading_day(now):
            return
        if (now.hour, now.minute) < (15, 10):
            return
        date = now.date().isoformat()
        try:
            acceptance.persist_daily_report(date, now=now)
        except Exception:
            logger.warning("acceptance report persist failed",
                           exc_info=True)
        try:
            if date in database.picks_dates(limit=5):
                return
            with self.state.lock:
                report = self.state.snapshot
                stocks = [dict(r) for r in self.state.stocks.values()]
                sectors = {k: dict(v)
                           for k, v in self.state.sectors.items()}
            if not stocks or not report or not report.get("ok"):
                logger.warning(
                    "daily picks snapshot skipped: no collector snapshot")
                return
            if str(report.get("quote_time") or "")[:10] != date:
                logger.warning(
                    "daily picks snapshot skipped: quote_time %s != %s",
                    report.get("quote_time"), date)
                return
            bundle = {"stocks": stocks, "sectors": sectors,
                      "snapshot": {**report,
                                   "snapshot_source":
                                   "collector_snapshot"}}
            picks = ai_analysis.get_picks(
                snapshot_id=report.get("snapshot_id"),
                collector_snapshot=bundle)
            picks_history.save_all(picks, date=date)
        except Exception:
            logger.warning("daily picks snapshot failed", exc_info=True)

    def _briefing_loop(self):
        # 09:10/15:10 locked briefings (trading days). Runs
        # outside the collect gate (09:10 is pre-open); generation
        # is idempotent via UNIQUE(date, kind) and push is
        # zero-request when no webhook is configured.
        while not self._stop.is_set():
            try:
                briefing.run_due(self.state)
                self._daily_validation()
            except Exception:
                logger.warning("briefing loop failed", exc_info=True)
            self._stop.wait(20)

    def _auction_loop(self):
        # 09:15-09:30 pre-open capture (Sina hq indicative price /
        # matched volume, labelled non-official in the payload).
        while not self._stop.is_set():
            try:
                now = datetime.now(TZ)
                if auction.in_auction_window(now):
                    symbols, cache_ts = database.load_symbols()
                    if symbols:
                        rows = sina.fetch_quotes_batch(symbols)
                        watch = [w["code"] for w in
                                 database.list_watchlist()]
                        auction.capture(rows, watch, captured_at=now)
            except Exception:
                logger.warning("auction capture failed", exc_info=True)
            self._stop.wait(30)

    def stop(self):
        self._stop.set()

    def _gate(self):
        return config.FORCE_COLLECT or in_collect_window(datetime.now(TZ))

    def _persist_snapshot_throttled(self, report, rows, sectors,
                                    indices):
        """Persist the validated snapshot for as_of replay, throttled
        to one bundle per quote minute (collector rounds are 15s;
        replay granularity is the minute, retention/prune is in
        database.save_market_snapshot: 7 days). Only called after a
        snapshot passed validation and was published; a persistence
        failure is logged and never blocks collection. Returns True
        when a row was written."""
        quote_time = report.get("quote_time") or report.get(
            "collected_at")
        minute = str(quote_time or "")[:16]  # YYYY-MM-DD HH:MM
        if not minute or minute == self._last_snapshot_minute \
                or report.get("snapshot_id") == self._last_snapshot_id:
            return False
        try:
            saved = database.save_market_snapshot(
                report.get("snapshot_id"), quote_time, rows,
                sectors=sectors, indices=indices,
                snapshot={**report,
                          "sector_status": getattr(
                              self.state, "sector_status", None)},
                collected_at=report.get("collected_at"),
                trading_phase=report.get("trading_phase", ""))
        except Exception:
            logger.warning("market snapshot persist failed",
                           exc_info=True)
            return False
        if saved:
            self._last_snapshot_minute = minute
            self._last_snapshot_id = report.get("snapshot_id")
        return saved

    def _market_loop(self):
        fails = 0
        while not self._stop.is_set():
            if not self._gate():
                self.state.collecting = False
                self._stop.wait(20)
                continue
            self._prune_expired_daily()
            started = time.time()
            self._round = {
                "date": datetime.now(TZ).date().isoformat(),
                "started_at": datetime.fromtimestamp(
                    started, TZ).isoformat(timespec="seconds"),
                "ok": False, "source_path": "", "fallback_reason": "",
                "received": None, "expected": None, "quote_time": "",
                "collected_at": "", "quote_lag_secs": None,
                "trading_phase": "", "error": ""}
            breaker = resilience.get_breaker("sina_market")
            try:
                if not breaker.allow():
                    raise resilience.CircuitOpenError(
                        "sina_market circuit OPEN "
                        f"(retry_after={breaker.snapshot()['retry_after_secs']}s)")
                self._collect_market()
                fails = 0
                breaker.record_success()
                self._round["ok"] = True
                database.save_health("sina_market", True, int(time.time()),
                                     latency_ms=int((time.time() - started) * 1000))
            except Exception as e:
                fails += 1
                breaker.record_failure(e)
                self._round["error"] = f"{type(e).__name__}: {e}"[:300]
                database.save_health("sina_market", False, int(time.time()),
                                     error=f"{type(e).__name__}: {e}")
            # Acceptance record: every attempt lands in
            # collector_rounds (completeness / quote lag / fallback
            # audit for a full trading day); failure to record must
            # never break collection.
            try:
                self._round["finished_at"] = datetime.now(
                    TZ).isoformat(timespec="seconds")
                self._round["duration_ms"] = int(
                    (time.time() - started) * 1000)
                database.save_collector_round(self._round)
            except Exception:
                logger.warning("collector round record failed",
                               exc_info=True)
            wait = config.MARKET_INTERVAL
            if fails:
                wait = min(300, config.MARKET_INTERVAL * (2 ** min(fails, 4)))
            self._stop.wait(max(1, wait - (time.time() - started)))

    def _collect_market(self):
        now_ts = int(time.time())
        collected = datetime.now(TZ)
        _pool = ThreadPoolExecutor(max_workers=2)
        _f_sec = _pool.submit(sina.fetch_sectors)
        _f_idx = _pool.submit(sina.fetch_indices)
        symbols, cache_ts = database.load_symbols()
        rows, expected, expected_total = [], None, None
        batch_breaker = resilience.get_breaker("sina_batch")
        if symbols and now_ts - cache_ts <= 36 * 3600:
            expected = symbols
            if self._round is not None:
                self._round["source_path"] = "batch"
            # execute_with_resilience: drift/403/429 opens
            # sina_batch immediately, short_circuit skips the
            # batch; either way rows=[] and the checked paginated
            # listing below serves the round (if that also fails,
            # the round raises and the last snapshot is reused).
            rows, batch_meta = \
                default_registry.execute_with_resilience(
                    "sina_batch",
                    lambda: sina.fetch_quotes_batch(symbols),
                    fallback_fn=lambda: [])
            if batch_meta["degraded"]:
                logger.warning(
                    "batch quotes degraded %s, paginated fallback",
                    batch_meta)
                if self._round is not None:
                    self._round["fallback_reason"] = (
                        "sina_batch_circuit_open"
                        if batch_meta["short_circuited"] else
                        f"batch_failed:{batch_meta.get('reason', '')}"
                    )[:300]
                rows = []
            report = snap.validate_snapshot(
                rows, expected_symbols=expected,
                prev_quote_time=self.state.quote_time,
                collected_at=collected) if rows else None
            if report is not None and not report["ok"]:
                batch_breaker.record_failure(
                    resilience.ERROR_TRANSPORT,
                    "batch snapshot rejected:"
                    + ",".join(report["reasons"]))
                logger.warning("batch snapshot rejected %s, paginated fallback",
                               report["reasons"])
                if self._round is not None:
                    self._round["fallback_reason"] = (
                        "batch_rejected:"
                        + ",".join(report["reasons"]))[:300]
                rows = []
        if not rows:  # fallback: paginated full listing (checked)
            if self._round is not None:
                self._round["source_path"] = "paginated_fallback"
                if not self._round.get("fallback_reason"):
                    self._round["fallback_reason"] = (
                        "sina_batch_circuit_open"
                        if batch_breaker.state == resilience.OPEN
                        else "no_symbol_cache_or_batch_empty")
            rows, expected_total = sina.fetch_symbol_list_checked("hs_a")
            expected = None
            report = snap.validate_snapshot(
                rows, expected_total=expected_total,
                prev_quote_time=self.state.quote_time,
                collected_at=collected)
            if report["ok"]:
                database.save_symbols(snap.dedupe_rows(rows), now_ts)
        if self._round is not None:
            self._round.update({
                "received": report.get("received"),
                "expected": report.get("expected"),
                "quote_time": str(report.get("quote_time") or ""),
                "collected_at": str(report.get("collected_at") or ""),
                "trading_phase": report.get("trading_phase", "")})
            _qt = snap._parse_time(report.get("quote_time"))
            _ct = snap._parse_time(report.get("collected_at"))
            if _qt and _ct:
                self._round["quote_lag_secs"] = round(
                    (_ct - _qt).total_seconds(), 3)
        if not report["ok"]:
            # 缺批/错股/重复/时间倒退：不覆盖上一完整快照。
            with self.state.lock:
                self.state.last_rejected = report
            raise RuntimeError(
                f"snapshot rejected {report['reasons']} "
                f"received={report['received']} expected={report['expected']}")
        rows = snap.dedupe_rows(rows)
        # Sectors/indices degrade independently: a sector timeout must
        # not block publishing validated stock quotes (PR1).
        sector_status = "ok"
        try:
            industry, concept = _f_sec.result()
            sectors = {**industry, **concept}
        except Exception:
            logger.warning("sector fetch failed, keep last sectors",
                           exc_info=True)
            sectors = self.state.sectors
            sector_status = "degraded"
        try:
            indices = _f_idx.result()
        except Exception:
            logger.warning("index fetch failed, keep last", exc_info=True)
            indices = self.state.indices
        _pool.shutdown(wait=False)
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
            self.state.updated_at = collected.isoformat()
            self.state.snapshot = report
            self.state.quote_time = report["quote_time"]
            self.state.collected_at = report["collected_at"]
            self.state.trading_phase = report["trading_phase"]
            self.state.sector_status = sector_status
            self.state.collecting = True
            summary = self.state.summary()
        # quote_time date check: after 09:35, if the whole market's
        # quote_time is still an old date, today is a closure the
        # calendar missed -- do not write fake minute aggregates or
        # replay snapshots for it (diagnosis Phase 0).
        _now = datetime.now(TZ)
        _qt = str(report.get("quote_time") or "")[:10]
        stale_quote_day = bool(
            _qt and _qt != _now.strftime("%Y-%m-%d")
            and (_now.hour, _now.minute) >= (9, 35)
            and not config.FORCE_COLLECT)
        if stale_quote_day:
            logger.warning(
                "quote_time %s != today %s after 09:35; treating as "
                "market closure, skipping minute aggregate/snapshot",
                _qt, _now.strftime("%Y-%m-%d"))
            self.state.trading_phase = "holiday"
        minute = _now.strftime("%Y-%m-%d %H:%M")
        if minute != self._last_minute and not stale_quote_day:
            self._last_minute = minute
            database.save_minute_aggregate(minute, summary)
            try:
                sentiment.record(stocks, now=_now)
            except Exception:
                logger.warning("sentiment record failed", exc_info=True)
        database.save_state("market_summary", {
            **summary, "updated_at": self.state.updated_at,
            "quote_time": self.state.quote_time,
            "collected_at": self.state.collected_at,
            "indices": indices})
        # 历史回放落库：校验通过并已发布后节流保存（约每分钟一份）。
        if not stale_quote_day:
            self._persist_snapshot_throttled(report, rows, sectors,
                                             indices)
        # 价格预警：每轮报价后评估触发（只提醒不下单），失败不拖垮采集。
        try:
            triggered = price_alerts.evaluate(
                stocks, now_ts=now_ts,
                snapshot_id=report["snapshot_id"],
                quote_time=report["quote_time"])
            for alert in triggered:
                event_bus.publish("alert", alert)
            # Optional Feishu/WeCom push; unconfigured = zero
            # requests, failures circuit-broken in webhook service.
            webhook.notify_alerts(triggered)
            discipline.notify_new_alerts(stocks)
        except Exception:
            logger.warning("price alert evaluate failed", exc_info=True)
        event_bus.publish("market", {
            "updated_at": self.state.updated_at, **summary,
            "indices": indices, "snapshot": report,
            "quote_time": report["quote_time"],
            "collected_at": report["collected_at"],
            "trading_phase": report["trading_phase"],
            "sector_status": sector_status})
        for ev in events:
            event_bus.publish("anomaly", ev)

    def _news_loop(self):
        fails = 0
        while not self._stop.is_set():
            if not self._gate():
                self._stop.wait(20)
                continue
            started = time.time()
            breaker = resilience.get_breaker("news")
            try:
                if not breaker.allow():
                    raise resilience.CircuitOpenError(
                        "news circuit OPEN "
                        f"(retry_after={breaker.snapshot()['retry_after_secs']}s)")
                items, errors = news_src.fetch_all_news()
                now_ts = int(time.time())
                now_str = datetime.fromtimestamp(
                    now_ts, TZ).strftime("%Y-%m-%d %H:%M:%S")
                for it in items:
                    # Stamp first-seen (persisted value wins) so a
                    # late-arriving item cannot enter an earlier
                    # evidence replay.
                    it["first_seen_at"] = (
                        database.news_first_seen(it.get("hash"))
                        or it.get("first_seen_at") or now_str)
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
                # Broadcast only newly-seen items; republishing the
                # whole batch every 30s duplicated every headline
                # in the frontend live list (diagnosis P0-7).
                for it in items:
                    if it.get("hash") not in known:
                        event_bus.publish("news", it)
                if errors and not items and len(errors) >= 9:
                    breaker.record_failure(
                        resilience.ERROR_TRANSPORT,
                        "; ".join(f"{k}:{v}" for k, v in errors.items()))
                else:
                    # Partial channel failure / quiet period: the
                    # news line itself is alive.
                    breaker.record_success()
                database.save_health(
                    "news", not errors, now_ts,
                    error="; ".join(f"{k}:{v}" for k, v in errors.items()),
                    latency_ms=int((time.time() - started) * 1000))
                # Back off only when every source failed; one permanently
                # down source must not stretch the poll interval to 5 min.
                fails = 0 if items or len(errors) < 9 else fails + 1
            except Exception as e:
                fails += 1
                breaker.record_failure(e)
                database.save_health("news", False, int(time.time()),
                                     error=f"{type(e).__name__}: {e}")
            wait = config.NEWS_INTERVAL
            if fails:
                wait = min(300, config.NEWS_INTERVAL * (2 ** min(fails, 4)))
            self._stop.wait(max(1, wait - (time.time() - started)))
