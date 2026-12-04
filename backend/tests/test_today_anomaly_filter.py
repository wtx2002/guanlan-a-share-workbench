"""Cross-day anomaly records must never be shown as today's."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from app import database

TZ = ZoneInfo("Asia/Shanghai")


def _ts(dt):
    return int(dt.timestamp())


def test_filter_day_anomalies_keeps_only_target_day():
    day = datetime(2026, 12, 4, 13, 30, tzinfo=TZ)
    items = [
        {"code": "000525", "ts": _ts(day - timedelta(days=1))},
        {"code": "000525", "ts": _ts(day)},
        {"code": "000525"},  # undated: dropped, never shown as today
        {"code": "000525", "ts": "bad"},
    ]
    out = database.filter_day_anomalies(items, day=day.date())
    assert len(out) == 1
    assert out[0]["ts"] == _ts(day)


def test_filter_day_anomalies_shanghai_boundary():
    # 2026-12-04 00:30 Shanghai is still 12-03 in UTC; must count as 12-04.
    early = datetime(2026, 12, 4, 0, 30, tzinfo=TZ)
    items = [{"code": "000525", "ts": _ts(early)}]
    assert database.filter_day_anomalies(items, day=early.date()) == items
    assert database.filter_day_anomalies(
        items, day=(early - timedelta(days=1)).date()) == []
