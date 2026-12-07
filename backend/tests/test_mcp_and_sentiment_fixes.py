"""MCP init-lock/TTL refresh + sentiment consecutive-gap fixes."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["GUANLAN_NO_COLLECT"] = "1"

from app import mcp_server
from app.services import sentiment


def _limit_up_stocks(code):
    # compute() takes a {code: stock} dict (snapshot shape).
    return {code: {"code": code, "name": code, "price": 11.0,
                   "prev_close": 10.0, "high": 11.0, "low": 10.0,
                   "pct": 10.0, "amount": 1e8}}


def test_sentiment_consecutive_across_weekend_is_preserved():
    row = sentiment.compute(
        _limit_up_stocks("600001"), "2026-12-07",
        prev_code_sets=[("2026-12-04", ["600001"])])
    assert row["max_consecutive"] == 2


def test_sentiment_consecutive_truncates_on_missing_trading_day():
    row = sentiment.compute(
        _limit_up_stocks("600001"), "2026-12-09",
        prev_code_sets=[("2026-12-07", ["600001"]),
                        ("2026-12-04", ["600001"])])
    assert row["max_consecutive"] == 1


def test_sentiment_consecutive_stops_at_later_gap():
    row = sentiment.compute(
        _limit_up_stocks("600001"), "2026-12-09",
        prev_code_sets=[("2026-12-08", ["600001"]),
                        ("2026-12-04", ["600001"])])
    assert row["max_consecutive"] == 2


def test_mcp_tools_count_matches_docstring():
    assert len(mcp_server.TOOLS) == 9
    assert "nine read-only tools" in (mcp_server.__doc__ or "").lower()


def test_mcp_hydrate_uses_init_lock_and_ttl_refresh(monkeypatch):
    from app import state as state_mod
    events = []

    class FakeLock:
        def __init__(self, path):
            events.append(f"lock_init:{path.endswith('.init.lock')}")

        def acquire(self, blocking=True, timeout=60):
            events.append("lock_acquire")
            return True

        def release(self):
            events.append("lock_release")

    monkeypatch.setattr(mcp_server, "CollectorLock", FakeLock)
    monkeypatch.setattr(mcp_server, "_db_initialized", False)
    monkeypatch.setattr(mcp_server, "_last_refresh_ts", 0.0)
    monkeypatch.setattr(mcp_server, "_REFRESH_INTERVAL_SEC", 5.0)
    monkeypatch.setattr(mcp_server.database, "init_db",
                        lambda _p: events.append("init_db"))
    monkeypatch.setattr(mcp_server.database, "today_anomalies",
                        lambda _n: [{"id": 1}])
    monkeypatch.setattr(mcp_server.database, "recent",
                        lambda _t, _n: [{"time": "10:00"}])
    # Actual API is load_state("market_summary"), not
    # load_market_summary().
    monkeypatch.setattr(mcp_server.database, "load_state",
                        lambda _k: None)
    monkeypatch.setattr(state_mod, "apply_saved_summary",
                        lambda _s: None)

    mcp_server._hydrate()
    assert events == ["lock_init:True", "lock_acquire",
                      "init_db", "lock_release"]
    assert state_mod.state.collector_role == "mcp-readonly"

    t0 = mcp_server._last_refresh_ts
    assert mcp_server._refresh_state(now=t0 + 1.0) is False
    assert mcp_server._refresh_state(now=t0 + 6.0) is True
