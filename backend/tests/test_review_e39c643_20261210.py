"""e39c643 复审报告 5 项 P1 + 4 项 P2 的反例测试。

逐项核对本地源码属实后修复；不照抄报告结论。
"""
import asyncio
import os
import sqlite3
import sys
import threading
import time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["GUANLAN_NO_COLLECT"] = "1"

import pytest
from fastapi.testclient import TestClient

from app import config, database, main
from app.api import system as system_api
from app.services import acceptance, ops, valuation
from app.services.market import MarketState

TZ = ZoneInfo("Asia/Shanghai")


# ---- P1 历史估值冒充当前值 ----

def _bars(start, count, raw=10.0):
    return [{"date": (start + timedelta(days=i)).isoformat(),
             "raw_close": raw} for i in range(count)]


def test_valuation_latest_day_negative_eps_not_current():
    fin = [{"REPORT_DATE": "2023-12-31", "NOTICE_DATE": "2024-03-01",
            "EPSJB": 1.0, "BPS": 5.0},
           {"REPORT_DATE": "2024-12-31", "NOTICE_DATE": "2025-04-02",
            "EPSJB": -1.0, "BPS": 5.0}]
    # 70 个有效样本后，末日披露年报 EPS=-1。
    bars = _bars(date(2025, 1, 20), 72)
    assert bars[-1]["date"] == "2025-04-01"
    bars.append({"date": "2025-04-02", "raw_close": 10.0})
    out = valuation.percentile_series(bars, fin)
    pe = out["pe"]
    assert pe["samples"] >= 60
    assert pe["status"] == "current_unavailable"
    assert pe["current"] is None
    assert pe["percentile_pct"] is None
    assert pe["latest_date"] == "2025-04-02"
    assert pe["to"] == "2025-04-01"  # 历史分布标注截至前日
    assert "非正" in pe["current_detail"]
    # PB 末日仍有效，当前值正常。
    assert out["pb"]["status"] == "ok"
    assert out["pb"]["current"] == 2.0
    assert out["pb"]["current_date"] == "2025-04-02"


def test_valuation_latest_day_missing_raw_price_not_current():
    fin = [{"REPORT_DATE": "2024-12-31", "NOTICE_DATE": "2025-03-01",
            "EPSJB": 1.0, "BPS": 5.0}]
    bars = _bars(date(2025, 3, 3), 70)
    bars.append({"date": "2025-05-12", "close": 5.0})  # 只有前复权价
    out = valuation.percentile_series(bars, fin)
    for key in ("pe", "pb"):
        assert out[key]["status"] == "current_unavailable"
        assert out[key]["current"] is None
        assert out[key]["percentile_pct"] is None
        assert "缺原始收盘价" in out[key]["current_detail"]


# ---- P1 按文件恢复静默丢 WAL 已提交记录 ----

def test_restore_includes_wal_committed_rows(tmp_path):
    database.init_db(str(tmp_path / "src.db"))
    database.add_note(1, "first", "body", [])
    # 第二条只进 WAL：关掉自动 checkpoint 并保持连接打开，
    # 主文件里没有这条。
    conn = sqlite3.connect(str(tmp_path / "src.db"))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA wal_autocheckpoint=0")
    conn.execute(
        "INSERT INTO notes(ts,title,body,tags) VALUES (2,'wal-only','b','[]')")
    conn.commit()
    assert os.path.getsize(str(tmp_path / "src.db") + "-wal") > 0
    database.init_db(str(tmp_path / "live.db"))
    database.add_note(3, "live", "body", [])
    try:
        database.restore_backup_file(str(tmp_path / "src.db"))
    finally:
        conn.close()
    titles = [n["title"] for n in database.list_notes()]
    assert "first" in titles and "wal-only" in titles


# ---- P1 收盘前验收为完整日 / 分母 ----

def _round(started, quote_time=None, finished=None):
    return {"date": "2026-12-04", "started_at": started,
            "finished_at": finished or started, "ok": True,
            "source_path": "batch", "fallback_reason": "",
            "received": 5581, "expected": 5581,
            "quote_time": quote_time or started,
            "collected_at": finished or started,
            "quote_lag_secs": 3.0, "duration_ms": 4000,
            "trading_phase": "afternoon", "error": ""}


def _slots(count):
    rows = []
    for i in range(count):
        base = (datetime(2026, 12, 4, 9, 30) if i < 480
                else datetime(2026, 12, 4, 13, 0))
        started = base + timedelta(seconds=15 * (i % 480))
        rows.append(_round(started.isoformat()))
    return rows


def test_acceptance_future_close_quote_not_confirmed(tmp_path):
    database.init_db(str(tmp_path / "t.db"))
    # 覆盖达标，但最后一轮 14:59:45 采集、源时钟快 15 秒报
    # 15:00:00：尚未观测到的收盘不确认。
    rows = _slots(960) + [_round(
        "2026-12-04T14:59:45", quote_time="2026-12-04T15:00:00",
        finished="2026-12-04T14:59:45")]
    out = acceptance.summarize("2026-12-04", rounds=rows)
    assert out["close_confirmed"] is False
    assert out["verdict"] == "partial_day"


def test_acceptance_expected_rounds_per_session_ceil(tmp_path):
    database.init_db(str(tmp_path / "t.db"))
    assert acceptance.expected_rounds(420) == 36
    assert acceptance.expected_rounds(15) == 960
    # 7 分钟间隔覆盖 33/36=91.67%，有收盘样本也不过 95%。
    rows = []
    for i in range(33):
        base = (datetime(2026, 12, 4, 9, 30) if i < 18
                else datetime(2026, 12, 4, 13, 0))
        started = base + timedelta(seconds=420 * (i % 18))
        rows.append(_round(started.isoformat()))
    rows.append(_round("2026-12-04T15:00:30",
                       quote_time="2026-12-04T15:00:00"))
    out = acceptance.summarize("2026-12-04", rounds=rows,
                               interval_secs=420)
    assert out["expected_rounds"] == 36
    assert out["covered_slots"] == 33
    assert out["close_confirmed"] is True
    assert out["verdict"] == "partial_day"


# ---- P1 大备份恢复阻塞事件循环 ----

def test_restore_runs_off_event_loop(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "live.db"))
    database.init_db(str(tmp_path / "live.db"))
    database.add_note(1, "keep", "body", [])
    payload = database.export_backup_bytes()
    seen = {}

    def slow_restore(path):
        seen["thread"] = threading.current_thread().name
        time.sleep(0.3)
        return {"rollback_path": None}

    monkeypatch.setattr(database, "restore_backup_file", slow_restore)
    with TestClient(main.app) as client:
        started = time.monotonic()
        r = client.post("/api/v1/system/restore", content=payload)
        elapsed = time.monotonic() - started
    assert r.status_code == 200
    assert elapsed >= 0.3  # 确实等恢复完成
    # 恢复在工作线程执行，不在事件循环线程。
    assert seen["thread"] != threading.main_thread().name


# ---- P2 只读 worker 盘中自检假绿 ----

def test_selftest_readonly_intraday_stale_not_ok(tmp_path):
    database.init_db(str(tmp_path / "t.db"))
    now = datetime(2026, 12, 10, 10, 0, tzinfo=TZ)  # 交易日盘中
    state = MarketState()
    state.collector_role = "readonly"
    state.collecting = False  # 本 worker 不采集
    state.quote_time = (now - timedelta(days=1)).isoformat()
    result = ops.selftest(state, now_ts=now.timestamp())
    check = {c["name"]: c for c in result["checks"]}["quotes_freshness"]
    assert check["age_secs"] == 86400
    assert check["ok"] is False
    # 缺源时间同样不假绿。
    state.quote_time = None
    result = ops.selftest(state, now_ts=now.timestamp())
    check = {c["name"]: c for c in result["checks"]}["quotes_freshness"]
    assert check["ok"] is False
    # 休市时段旧报价保留待机语义。
    state.quote_time = (now - timedelta(days=1)).isoformat()
    evening = datetime(2026, 12, 10, 20, 0, tzinfo=TZ)
    result = ops.selftest(state, now_ts=evening.timestamp())
    check = {c["name"]: c for c in result["checks"]}["quotes_freshness"]
    assert check["ok"] is True


def test_apply_saved_summary_explicit_none_clears_quote_time():
    from app import state as state_mod
    old_q, old_c = state_mod.state.quote_time, state_mod.state.collected_at
    try:
        state_mod.state.quote_time = "2026-12-09T10:00:00+08:00"
        state_mod.state.collected_at = "2026-12-09T10:00:01+08:00"
        state_mod.apply_saved_summary(
            {"quote_time": None, "collected_at": None})
        assert state_mod.state.quote_time is None
        assert state_mod.state.collected_at is None
    finally:
        state_mod.state.quote_time = old_q
        state_mod.state.collected_at = old_c


# ---- P2 取消下载遗留备份 ----

def test_backup_download_disconnect_cleans_snapshot(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "live.db"))
    database.init_db(str(tmp_path / "live.db"))
    database.add_note(1, "keep", "body", [])
    response = system_api.backup()
    path = response.path
    assert os.path.exists(path)

    async def receive():
        return {"type": "http.disconnect"}

    async def send(_message):
        raise RuntimeError("client disconnected")

    scope = {"type": "http", "method": "GET", "headers": []}
    with pytest.raises(RuntimeError):
        asyncio.run(response(scope, receive, send))
    assert not os.path.exists(path)


# ---- P2 损坏的 SQLite 备份返回 400 ----

def test_corrupt_backup_returns_400(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "live.db"))
    database.init_db(str(tmp_path / "live.db"))
    database.add_note(1, "keep", "body", [])
    good = database.export_backup_bytes()
    truncated = good[:len(good) // 2]  # 保留文件头，截半
    assert truncated.startswith(b"SQLite format 3\x00")
    with pytest.raises(ValueError):
        database.validate_backup_bytes(truncated)
    with TestClient(main.app) as client:
        r = client.post("/api/v1/system/restore", content=truncated)
        assert r.status_code == 400
    assert database.list_notes()[0]["title"] == "keep"
