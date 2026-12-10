"""P0 stale-quote alerts (2026-12-10): identity completeness and
per-quote freshness are separate verdicts. 99 yesterday-close
quotes + 1 fresh quote is publishable for display but not fresh;
stale / no-time quotes never trigger alerts nor move the cross
baseline. Suspension exempts a row from the freshness-fault count
only on an explicit marker -- never by guessing from volume/price.
Synthetic, no network."""
from datetime import datetime
from zoneinfo import ZoneInfo

from app import database
from app.services import alerts as alert_svc
from app.services import snapshot as snap

TZ = ZoneInfo("Asia/Shanghai")
NOW = datetime(2026, 12, 10, 10, 0, tzinfo=TZ)
NOW_TS = int(NOW.timestamp())
FRESH = "2026-12-10 09:59:00"
YESTERDAY_CLOSE = "2026-12-09 15:00:00"


def _row(i, quote_time, **kw):
    return {"symbol": f"sh{600000 + i}", "code": f"{600000 + i}",
            "name": f"股{i}", "price": 9.0, "quote_time": quote_time, **kw}


def test_99_stale_1_fresh_identity_complete_but_not_fresh():
    rows = [_row(i, YESTERDAY_CLOSE) for i in range(99)]
    rows.append(_row(100, FRESH))
    report = snap.validate_snapshot(rows, expected_symbols=rows,
                                    collected_at=NOW)
    # Codes all received: publishable for display...
    assert report["ok"] and report["identity_ok"]
    assert report["completeness"] == "complete"
    assert report["received"] == 100 and report["missing"] == 0
    # ...but the batch is not fresh, and says so per stock.
    assert not report["quote_fresh_ok"]
    assert report["quote_freshness"] == "stale"
    assert report["fresh_quotes"] == 1
    assert report["stale_quotes"] == 99
    assert report["missing_quote_time"] == 0
    assert "stale_quotes:99" in report["quote_freshness_reasons"]
    assert "stale_quotes:99" not in report["reasons"]
    assert report["quote_time"].startswith("2026-12-10T09:59")
    assert report["oldest_quote_time"].startswith("2026-12-09T15:00")
    assert report["by_exchange"]["sh"]["stale"] == 99
    assert report["by_exchange"]["sh"]["fresh"] == 1


def test_no_time_quotes_unknown_freshness_not_fresh():
    rows = [_row(i, None) for i in range(3)] + [_row(3, FRESH)]
    # A row with the key absent entirely is also no-time.
    del rows[0]["quote_time"]
    report = snap.validate_snapshot(rows, expected_symbols=rows,
                                    collected_at=NOW)
    assert report["ok"] and report["completeness"] == "complete"
    assert not report["quote_fresh_ok"]
    assert report["quote_freshness"] == "unknown"
    assert report["missing_quote_time"] == 3
    assert report["fresh_quotes"] == 1


def test_all_fresh_is_fresh_and_future_is_not():
    rows = [_row(i, FRESH) for i in range(3)]
    report = snap.validate_snapshot(rows, expected_symbols=rows,
                                    collected_at=NOW)
    assert report["quote_fresh_ok"]
    assert report["quote_freshness"] == "fresh"
    assert report["quote_freshness_reasons"] == []
    future = [_row(0, "2026-12-10 10:30:00")]
    report = snap.validate_snapshot(future, expected_symbols=future,
                                    collected_at=NOW)
    assert not report["quote_fresh_ok"]
    assert report["future_quotes"] == 1


def test_suspended_only_on_explicit_marker():
    rows = [_row(0, YESTERDAY_CLOSE, suspended=True),
            _row(1, FRESH)]
    report = snap.validate_snapshot(rows, expected_symbols=rows,
                                    collected_at=NOW)
    # Explicitly suspended: not a collection/freshness fault.
    assert report["suspended_quotes"] == 1
    assert report["stale_quotes"] == 0
    assert report["quote_fresh_ok"]
    assert report["suspended_sample"] == ["sh600000"]
    # No marker: zero volume / price == prev_close must NOT be
    # guessed into suspension; it stays a stale-quote fault.
    guessed = [_row(0, YESTERDAY_CLOSE, volume=0, prev_close=9.0),
               _row(1, FRESH)]
    report = snap.validate_snapshot(guessed, expected_symbols=guessed,
                                    collected_at=NOW)
    assert report["suspended_quotes"] == 0
    assert report["stale_quotes"] == 1
    assert not report["quote_fresh_ok"]
    all_suspended = [_row(0, YESTERDAY_CLOSE, suspended=True)]
    report = snap.validate_snapshot(all_suspended,
                                    expected_symbols=all_suspended,
                                    collected_at=NOW)
    assert report["quote_freshness"] == "suspended"
    assert not report["quote_fresh_ok"] and report["stale_quotes"] == 0
    assert snap.is_suspended({"trade_status": "停牌"})
    assert not snap.is_suspended({"volume": 0, "price": 9.0,
                                  "prev_close": 9.0})
    assert not snap.is_suspended({"suspended": False})


def _setup(tmp_path):
    database.init_db(str(tmp_path / "t.db"))
    alert_svc._prev_price.clear()


def test_stale_and_no_time_never_trigger_despite_fresh_batch(tmp_path):
    _setup(tmp_path)
    alert_svc.create("sh600000", "down", 9.5)   # yesterday close
    alert_svc.create("sh600001", "down", 9.5)   # no quote_time
    alert_svc.create("sh600002", "down", 9.5)   # fresh, triggers
    stocks = {
        "600000": _row(0, YESTERDAY_CLOSE),
        "600001": {"code": "600001", "price": 9.0},
        "600002": _row(2, FRESH),
    }
    hit = alert_svc.evaluate(
        stocks, now_ts=NOW_TS, snapshot_id="snap1",
        quote_time="2026-12-10T09:59:00+08:00")  # fresh batch max
    assert [h["code"] for h in hit] == ["600002"]
    # Trigger records the stock's own quote time, not the batch's.
    assert hit[0]["triggered_quote_time"].startswith("2026-12-10T09:59")
    # The other two alerts are still pending, not consumed.
    pending = {r["code"] for r in
               database.list_price_alerts(include_triggered=False)}
    assert pending == {"600000", "600001"}


def test_suspended_never_triggers_even_with_fresh_time(tmp_path):
    _setup(tmp_path)
    alert_svc.create("sh600000", "down", 9.5)
    stocks = {"600000": _row(0, FRESH, suspended=True)}
    assert alert_svc.evaluate(stocks, now_ts=NOW_TS) == []


def test_stale_no_time_do_not_move_cross_baseline(tmp_path):
    _setup(tmp_path)
    alert_svc.create("sh600000", "down", 9.5, trigger_mode="cross")
    # Fresh baseline above the line.
    assert alert_svc.evaluate(
        {"600000": _row(0, FRESH, price=10.0)}, now_ts=NOW_TS) == []
    assert alert_svc._prev_price["600000"] == 10.0
    # Stale quote below the line: no trigger, baseline intact.
    assert alert_svc.evaluate(
        {"600000": _row(0, YESTERDAY_CLOSE, price=9.0)},
        now_ts=NOW_TS + 15,
        quote_time="2026-12-10T10:00:00+08:00") == []
    assert alert_svc._prev_price["600000"] == 10.0
    # No-time quote below the line: same.
    assert alert_svc.evaluate(
        {"600000": {"code": "600000", "price": 9.0}},
        now_ts=NOW_TS + 30) == []
    assert alert_svc._prev_price["600000"] == 10.0
    # A genuinely fresh quote crossing down still triggers.
    hit = alert_svc.evaluate(
        {"600000": _row(0, "2026-12-10 10:01:00", price=9.0)},
        now_ts=NOW_TS + 60)
    assert [h["code"] for h in hit] == ["600000"]


def test_cross_baseline_not_seeded_by_stale_quote(tmp_path):
    _setup(tmp_path)
    alert_svc.create("sh600000", "down", 9.5, trigger_mode="cross")
    # Stale price above the line must not seed the baseline, so a
    # later fresh price below the line is not a "cross" from it.
    alert_svc.evaluate(
        {"600000": _row(0, YESTERDAY_CLOSE, price=10.0)},
        now_ts=NOW_TS)
    assert "600000" not in alert_svc._prev_price
    assert alert_svc.evaluate(
        {"600000": _row(0, FRESH, price=9.0)}, now_ts=NOW_TS + 15) == []
