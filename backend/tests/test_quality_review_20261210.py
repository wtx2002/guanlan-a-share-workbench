"""2026-12-10 代码审查报告十项缺陷 + 路线第2/3项的反例测试。

每项都按报告给的错误样例构造，断言修后行为；不照抄报告结论，
本地源码核对属实后才修（见交付报告逐项证据）。
"""
import os
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["GUANLAN_NO_COLLECT"] = "1"

import pytest
from fastapi.testclient import TestClient

from app import config, database, main, mcp_server
from app.services import (
    acceptance,
    anomaly_reasons,
    datacenter,
    financial,
    ops,
    picks_history,
    score_validation,
    stock_evidence,
    valuation,
)
from app.services.market import MarketState

TZ = ZoneInfo("Asia/Shanghai")


# ---- 1 估值前视与错价 ----

def _fin_rows():
    return [
        {"REPORT_DATE": "2024-03-31", "NOTICE_DATE": "2024-04-30",
         "EPSJB": 0.25, "BPS": 4.0},
        {"REPORT_DATE": "2024-12-31", "NOTICE_DATE": "2025-03-01",
         "EPSJB": 1.0, "BPS": 5.0},
        {"REPORT_DATE": "2025-03-31", "NOTICE_DATE": "2025-04-30",
         "EPSJB": 0.25, "BPS": 5.5},
    ]


def _bars(start, count, raw=10.0):
    return [{"date": (start + timedelta(days=i)).isoformat(),
             "raw_close": raw, "close": raw / 2}
            for i in range(count)]


def test_valuation_future_correction_does_not_rewrite_history():
    bars = _bars(date(2025, 5, 1), 70)
    before = valuation.percentile_series(bars, _fin_rows())
    correction = {"REPORT_DATE": "2024-12-31",
                  "NOTICE_DATE": "2025-09-01",
                  "EPSJB": 2.0, "BPS": 10.0}
    after = valuation.percentile_series(bars, _fin_rows() + [correction])
    # 九月披露的旧期更正不能改变五月至七月的历史估值。
    assert after == before
    assert before["pe"]["current"] == 10.0  # TTM EPS=1.0
    # 更正披露后：旧期更新进 TTM，但当前期仍是最新季报，
    # PB 用季报 BPS 5.5，不被旧期 BPS 10 替换。
    later = valuation.percentile_series(
        _bars(date(2025, 9, 2), 70), _fin_rows() + [correction])
    assert later["pb"]["current"] == round(10.0 / 5.5, 2)


def test_valuation_no_notice_date_and_missing_raw_price():
    bars = _bars(date(2025, 5, 1), 60)
    no_notice = [dict(r, NOTICE_DATE="") for r in _fin_rows()]
    out = valuation.percentile_series(bars, no_notice)
    assert out["pe"]["samples"] == 0
    assert out["pb"]["samples"] == 0
    # 60 根里一根只有前复权价、缺原始价：只计 59 根。
    bars[0] = {"date": bars[0]["date"], "close": 5.0}
    out = valuation.percentile_series(bars, _fin_rows())
    assert out["pe"]["samples"] == 59
    assert out["pb"]["samples"] == 59


# ---- 2 异动回放串日 ----

def test_reason_cards_historical_day_isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "t.db"))
    database.init_db(str(tmp_path / "t.db"))
    # 内存里有今天的实时异动，查无记录的历史日不能串过来。
    monkeypatch.setattr(main.state, "anomalies", [{
        "code": "000001", "name": "测试股", "kind": "surge",
        "ts": int(time.time())}])
    monkeypatch.setattr(main.state, "news", [{
        "text": "测试股公告", "credibility": "official",
        "time": "2026-12-10 09:00:00",
        "first_seen_at": "2026-12-10 09:00:00"}])
    monkeypatch.setattr(main.state, "sectors",
                        {"BK1": {"name": "半导体", "pct": 5.0}})
    with TestClient(main.app) as client:
        r = client.get("/api/v1/anomalies/reason-cards",
                       params={"date": "2020-01-02"})
        assert r.status_code == 200
        assert r.json()["cards"] == []
        r = client.get("/api/v1/anomalies/reason-cards",
                       params={"date": "不是日期"})
        assert r.status_code == 422


def test_reason_cards_history_no_current_sector_mapping(
        tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "t.db"))
    database.init_db(str(tmp_path / "t.db"))
    anchor = datetime(2026, 12, 7, 10, 0, tzinfo=TZ)
    database.save_anomaly(int(anchor.timestamp()), {
        "code": "000001", "name": "测试股", "kind": "surge",
        "symbol": "sz000001", "ts": int(anchor.timestamp())})
    database.save_news(int(anchor.timestamp()) - 3600, {
        "source": "announcement", "credibility": "official",
        "time": "2026-12-07 09:00:00",
        "first_seen_at": "2026-12-07 09:00:00",
        "text": "测试股公告", "score": 8,
        "stocks": [{"symbol": "sz000001", "name": "测试股"}],
        "hash": "hist-news-1"})
    # 查询日之后 3000 条新闻不能挤掉当天公告。
    conn = sqlite3.connect(str(tmp_path / "t.db"))
    future_ts = int(anchor.timestamp()) + 10 * 86400
    conn.executemany(
        "INSERT OR IGNORE INTO news_events"
        "(ts,source,score,text,payload,hash) VALUES(?,?,?,?,?,?)",
        [(future_ts + i, "x", 1, "未来新闻", "{}", f"future-{i}")
         for i in range(3000)])
    conn.commit()
    conn.close()
    monkeypatch.setattr(
        datacenter, "board_mapping",
        lambda: (_ for _ in ()).throw(AssertionError("不该取当前映射")))
    monkeypatch.setattr(main.state, "sectors",
                        {"BK1": {"name": "半导体", "pct": 5.0}})
    with TestClient(main.app) as client:
        r = client.get("/api/v1/anomalies/reason-cards",
                       params={"date": "2026-12-07"})
    assert r.status_code == 200
    card = r.json()["cards"][0]
    assert card["conclusion"] == "有明确催化"
    assert card["sector_evidence"] == []
    assert "历史日无板块映射" in r.json()["board_mapping"]["error"]


# ---- 3 催化证据错误升级 ----

def _anomaly(ts):
    return {"code": "000001", "name": "测试股", "kind": "surge",
            "symbol": "sz000001", "ts": ts, "price": 11.0, "pct": 10.0}


def _news(text, credibility, when):
    return {"source": "x", "credibility": credibility, "time": when,
            "first_seen_at": when, "text": text, "score": 8,
            "stocks": [{"symbol": "sz000001", "name": "测试股"}]}


def test_unknown_source_not_upgraded_to_catalyst():
    anchor = datetime(2026, 12, 7, 10, 0, tzinfo=TZ)
    ts = int(anchor.timestamp())
    unknown = _news("测试股获大单", "", "2026-12-07 09:00:00")
    out = anomaly_reasons.build_cards([_anomaly(ts)], [unknown])
    card = out["cards"][0]
    assert card["evidence"][0]["label"] == "未标注来源"  # 仍展示
    assert card["conclusion"] != "有明确催化"
    # 正式证据在异动之后、未知来源在异动之前：不能说事前已知。
    formal_after = _news("测试股正式公告", "official",
                         "2026-12-07 11:00:00")
    out = anomaly_reasons.build_cards(
        [_anomaly(ts)], [unknown, formal_after])
    card = out["cards"][0]
    assert card["conclusion"] == "有明确催化"
    assert "不能倒推为异动前已知" in card["conclusion_detail"]


# ---- 4 评分组与涨幅组错日比较 ----

def _perf_row(code, rel):
    horizons = {}
    for h in picks_history.PERFORMANCE_HORIZONS:
        horizons[str(h)] = (
            {"status": "ok", "return_pct": rel,
             "relative_return_pct": rel, "benchmark_return_pct": 0.0}
            if rel is not None else {"status": "missing"})
    return {"code": code, "horizons": horizons}


def test_score_validation_paired_days_only(monkeypatch):
    items = [{"code": "000001", "score": 90, "pct": 1.0},
             {"code": "000002", "score": 50, "pct": 9.0}]
    dates = ["2026-11-02", "2026-11-03", "2026-11-04"]
    monkeypatch.setattr(
        database, "list_picks_snapshots",
        lambda board, date_from="", date_to="": [
            {"date": d, "version": 1, "items": items} for d in dates])
    # 评分组三天都有收益，涨幅组只有中间一天；同日差为 +9pp，
    # 错日均值相减会得到负数。
    perf = {
        dates[0]: [_perf_row("000001", -20.0), _perf_row("000002", None)],
        dates[1]: [_perf_row("000001", 10.0), _perf_row("000002", 1.0)],
        dates[2]: [_perf_row("000001", -20.0), _perf_row("000002", None)],
    }
    monkeypatch.setattr(
        picks_history, "board_performance",
        lambda board, day, version=None, daily_fetcher=None,
        benchmark_symbol=None: {"items": perf[day]})
    result = score_validation.evaluate(
        board="short", top_n=1, cost_bps=0, min_cohorts=1)
    h1 = result["horizons"]["1"]
    assert h1["paired_cohorts"]["days"] == 1
    assert h1["score_minus_pct_net_relative_pp"] == 9.0
    # 覆盖率分母包括无收益候选：涨幅组 1/3。
    assert h1["pct_only"]["count_total"] == 3
    assert h1["pct_only"]["coverage"] == round(1 / 3, 4)
    assert result["sample_progress"]["paired_days_by_horizon"]["1"] == 1


def test_score_validation_no_overlap_no_diff(monkeypatch):
    items = [{"code": "000001", "score": 90, "pct": 1.0},
             {"code": "000002", "score": 50, "pct": 9.0}]
    dates = ["2026-11-02", "2026-11-03"]
    monkeypatch.setattr(
        database, "list_picks_snapshots",
        lambda board, date_from="", date_to="": [
            {"date": d, "version": 1, "items": items} for d in dates])
    perf = {
        dates[0]: [_perf_row("000001", 5.0), _perf_row("000002", None)],
        dates[1]: [_perf_row("000001", None), _perf_row("000002", 5.0)],
    }
    monkeypatch.setattr(
        picks_history, "board_performance",
        lambda board, day, version=None, daily_fetcher=None,
        benchmark_symbol=None: {"items": perf[day]})
    result = score_validation.evaluate(
        board="short", top_n=1, cost_bps=0, min_cohorts=1)
    h1 = result["horizons"]["1"]
    assert h1["paired_cohorts"]["days"] == 0
    assert h1["score_minus_pct_net_relative_pp"] is None
    assert h1["status"] == "insufficient_data"
    assert result["conclusion"] is None


# ---- 5 样本积累误判 ----

def test_sample_progress_counts_overlap_days_only(tmp_path):
    database.init_db(str(tmp_path / "t.db"))
    database.save_picks_snapshot("2026-12-07", "short", [])
    database.save_sentiment_daily({
        "date": "2026-12-08", "limit_up": 0, "limit_down": 0,
        "broken_board": 0, "max_consecutive": 0, "up": 0, "down": 0, "flat": 0,
        "total_amount": 0, "temperature": 0,
        "updated_at": "2026-12-08 15:00:00"})
    progress = acceptance.sample_progress()
    assert progress["picks_snapshot_days"] == 1
    assert progress["sentiment_days"] == 1
    assert progress["accumulated_days"] == 0  # 日期不同不算一天
    database.save_sentiment_daily({
        "date": "2026-12-07", "limit_up": 0, "limit_down": 0,
        "broken_board": 0, "max_consecutive": 0, "up": 0, "down": 0, "flat": 0,
        "total_amount": 0, "temperature": 0,
        "updated_at": "2026-12-07 15:00:00"})
    assert acceptance.sample_progress()["accumulated_days"] == 1


# ---- 6 陈旧行情自检假绿 ----

def test_selftest_uses_source_quote_time(tmp_path):
    database.init_db(str(tmp_path / "t.db"))
    now = datetime(2026, 12, 10, 10, 0, tzinfo=TZ)
    state = MarketState()
    state.collecting = True
    state.collector_role = "collector"
    state.updated_at = now.isoformat()  # 本地刚采集
    state.collected_at = now.isoformat()
    state.quote_time = (now - timedelta(days=1)).isoformat()  # 源报价昨天
    result = ops.selftest(state, now_ts=now.timestamp())
    check = {c["name"]: c for c in result["checks"]}["quotes_freshness"]
    assert check["age_secs"] == 86400
    assert check["ok"] is False
    # 采集中缺源时间：报未知，不假绿。
    state.quote_time = None
    result = ops.selftest(state, now_ts=now.timestamp())
    check = {c["name"]: c for c in result["checks"]}["quotes_freshness"]
    assert check["ok"] is False
    assert "未知" in check["detail"]
    # 非采集时段（午休）保留待机语义；盘中只读 worker
    # 拿到旧报价不再假绿，见复审反例测试。
    state.collecting = False
    lunch = datetime(2026, 12, 10, 12, 0, tzinfo=TZ)
    result = ops.selftest(state, now_ts=lunch.timestamp())
    check = {c["name"]: c for c in result["checks"]}["quotes_freshness"]
    assert check["ok"] is True


# ---- 7 不完整日被判完整 ----

def _round(started, quote_time=None):
    return {"date": "2026-12-04", "started_at": started,
            "finished_at": started, "ok": True,
            "source_path": "batch", "fallback_reason": "",
            "received": 5581, "expected": 5581,
            "quote_time": quote_time or started,
            "collected_at": started, "quote_lag_secs": 3.0,
            "duration_ms": 4000, "trading_phase": "morning",
            "error": ""}


def _slots(count, quote_time=None):
    rows = []
    base_am = datetime(2026, 12, 4, 9, 30)
    base_pm = datetime(2026, 12, 4, 13, 0)
    for i in range(count):
        base = base_am if i < 480 else base_pm
        started = base + timedelta(seconds=15 * (i % 480))
        rows.append(_round(started.isoformat(),
                           quote_time=quote_time))
    return rows


def test_acceptance_incomplete_day_not_complete(tmp_path):
    database.init_db(str(tmp_path / "t.db"))
    # 912 个成功时槽、最后一笔 14:47:45、无收盘报价。
    rows = _slots(912)
    assert rows[-1]["started_at"].endswith("14:47:45")
    out = acceptance.summarize("2026-12-04", rounds=rows)
    assert out["covered_slots"] == 912
    assert out["close_confirmed"] is False
    assert out["verdict"] == "partial_day"
    # 同一时槽重复成功不重复计数。
    out = acceptance.summarize(
        "2026-12-04", rounds=_slots(480) + _slots(480))
    assert out["covered_slots"] == 480
    # 15:00 后请求但源报价仍是收盘前旧价：不通过。
    rows = _slots(960) + [_round("2026-12-04T15:00:30",
                                 quote_time="2026-12-04T14:59:00")]
    out = acceptance.summarize("2026-12-04", rounds=rows)
    assert out["completeness_rate"] >= 0.95
    assert out["close_confirmed"] is False
    assert out["verdict"] == "partial_day"
    # 覆盖达标且取得当日收盘报价才判完整。
    rows = _slots(960) + [_round("2026-12-04T15:00:30",
                                 quote_time="2026-12-04T15:00:00")]
    out = acceptance.summarize("2026-12-04", rounds=rows)
    assert out["close_confirmed"] is True
    assert out["verdict"] == "complete_day"


# ---- 8 迁移锁超时仍写库 ----

class _TimeoutLock:
    def __init__(self, path):
        self.path = path

    def acquire(self, blocking=False, timeout=30.0):
        return False

    def release(self):
        pass


def test_migration_lock_timeout_never_writes(monkeypatch):
    calls = []
    monkeypatch.setattr(database, "init_db",
                        lambda path: calls.append(path))
    monkeypatch.setattr(main, "CollectorLock", _TimeoutLock)
    with pytest.raises(RuntimeError, match="未执行迁移"):
        with TestClient(main.app):
            pass
    assert calls == []
    monkeypatch.setattr(mcp_server, "CollectorLock", _TimeoutLock)
    monkeypatch.setattr(mcp_server, "_db_initialized", False)
    with pytest.raises(RuntimeError, match="未执行迁移"):
        mcp_server._init_db_locked()
    assert calls == []
    assert mcp_server._db_initialized is False  # 可重试


# ---- 路线2 合并同键请求 ----

def test_cached_same_key_builds_once():
    stock_evidence.reset_caches_for_tests()
    cache = {}
    builds = []
    barrier = threading.Barrier(8)

    def build():
        builds.append(1)
        time.sleep(0.2)
        return {"status": "ok", "stale": False}

    results = []

    def worker():
        barrier.wait()
        results.append(stock_evidence._cached(cache, "600601", 60, build))

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert len(builds) == 1
    assert len(results) == 8
    assert all(r["status"] == "ok" for r in results)
    assert stock_evidence.cache_stats()["coalesced"] == 7


def test_cached_different_keys_concurrent_and_error_releases():
    stock_evidence.reset_caches_for_tests()
    cache = {}
    started = []
    both_started = threading.Event()

    def make_build(name):
        def build():
            started.append(name)
            if len(started) == 2:
                both_started.set()
            assert both_started.wait(timeout=5)
            return {"status": "ok", "stale": False, "name": name}
        return build

    results = {}
    threads = [
        threading.Thread(
            target=lambda k=k: results.__setitem__(
                k, stock_evidence._cached(cache, k, 60, make_build(k))))
        for k in ("600601", "000001")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert set(results) == {"600601", "000001"}  # 不同键确实并发

    # 构建异常释放等待者；有过期缓存时带陈旧标签。
    cache["600601"] = (time.time() - 100,
                       {"status": "ok", "stale": False})

    def boom():
        time.sleep(0.1)
        raise RuntimeError("源故障")

    outcomes = []
    threads = [threading.Thread(
        target=lambda: outcomes.append(
            stock_evidence._cached(cache, "600601", 60, boom)))
        for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert len(outcomes) == 4
    assert all(o["stale"] is True and "源故障" in o["error"]
               for o in outcomes)
    # 无缓存时异常抛给每个等待者，不死等。
    errors = []

    def worker():
        try:
            stock_evidence._cached(cache, "999999", 60, boom)
        except RuntimeError as e:
            errors.append(str(e))

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert len(errors) == 4


def test_financial_caches_have_capacity_caps(monkeypatch):
    # 财报组合缓存与批量财报缓存、证据缓存都设上限并淘汰最久未用。
    assert financial.CACHE_MAX_ENTRIES > 0
    assert datacenter.FIN_CACHE_MAX_ENTRIES > 0
    cache = {}
    for i in range(5):
        stock_evidence._cached(
            cache, f"60060{i}", 60,
            lambda i=i: {"status": "ok", "stale": False, "i": i},
            max_entries=3)
    assert len(cache) == 3
    assert "600600" not in cache and "600604" in cache


# ---- 路线3 大备份按块处理 ----

def test_backup_restore_file_roundtrip_and_invalid(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "live.db"))
    database.init_db(str(tmp_path / "src.db"))
    database.add_note(1, "from-backup", "body", [])
    path = database.export_backup_file()
    try:
        database.init_db(str(tmp_path / "live.db"))
        database.add_note(2, "live", "body", [])
        result = database.restore_backup_file(path)
        assert database.list_notes()[0]["title"] == "from-backup"
        assert result["rollback_path"]
        assert os.path.exists(result["rollback_path"])
        # 无效库 400 口径：抛 ValueError 且原库不变。
        bad = tmp_path / "bad.db"
        bad.write_bytes(b"not a db")
        with pytest.raises(ValueError):
            database.restore_backup_file(str(bad))
        assert database.list_notes()[0]["title"] == "from-backup"
        # 超限拒绝。
        with pytest.raises(ValueError, match="too large"):
            database.restore_backup_file(path, max_bytes=1024)
    finally:
        if os.path.exists(path):
            os.unlink(path)


def test_backup_restore_api_status_and_temp_cleanup(tmp_path, monkeypatch):
    import glob
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "live.db"))
    database.init_db(str(tmp_path / "live.db"))
    database.add_note(1, "keep", "body", [])
    pattern = os.path.join(str(tmp_path), "guanlan-*.db*")
    before = set(glob.glob(pattern))
    with TestClient(main.app) as client:
        r = client.post("/api/v1/system/restore",
                        content=b"not a db at all")
        assert r.status_code == 400
        monkeypatch.setattr(config, "RESTORE_MAX_BYTES", 10)
        r = client.post("/api/v1/system/restore", content=b"x" * 100)
        assert r.status_code == 413
        monkeypatch.setattr(config, "RESTORE_MAX_BYTES", 1024 * 1024)
        r = client.get("/api/v1/system/backup")
        assert r.status_code == 200
        assert r.content.startswith(b"SQLite format 3\x00")
        r = client.post("/api/v1/system/restore", content=r.content)
        assert r.status_code == 200
    assert database.list_notes()[0]["title"] == "keep"
    assert set(glob.glob(pattern)) == before  # 临时文件回收


# 子进程各自允许 300s（生成+恢复 256MiB），单测超时须覆盖两者，
# 否则慢速 Windows CI 运行器上 pytest-timeout 的 120s 先杀测试。
@pytest.mark.timeout(660)
def test_large_backup_restore_memory_bounded():
    """256MiB 合成备份恢复，峰值内存增量 <128MiB。

    生成夹具与测量恢复分两个进程（同进程先生成大库会抬高
    历时峰值、掩盖恢复增长）；恢复进程从空闲峰值计量。
    Windows 无 resource 模块，取进程工作集峰值；Linux 取
    ru_maxrss（KB），macOS 为字节，统一换算字节。"""
    gen_script = r"""
import os, sqlite3, sys
sys.path.insert(0, sys.argv[1])
os.environ["GUANLAN_NO_COLLECT"] = "1"
from app import database
work = sys.argv[2]
database.init_db(os.path.join(work, "src.db"))
database.add_note(1, "big-backup", "body", [])
conn = sqlite3.connect(os.path.join(work, "src.db"))
conn.execute("CREATE TABLE big_blob (x BLOB)")
conn.execute("INSERT INTO big_blob VALUES (zeroblob(256*1024*1024))")
conn.commit(); conn.close()
path = database.export_backup_file()
print(f"PATH={path} SIZE={os.path.getsize(path)}")
"""
    restore_script = r"""
import os, sys
sys.path.insert(0, sys.argv[1])
os.environ["GUANLAN_NO_COLLECT"] = "1"
from app import database
work, path = sys.argv[2], sys.argv[3]

def peak_bytes():
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes
        class PMC(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD),
                        ("PageFaultCount", wintypes.DWORD),
                        ("PeakWorkingSetSize", ctypes.c_size_t),
                        ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t),
                        ("PeakPagefileUsage", ctypes.c_size_t)]
        pmc = PMC()
        pmc.cb = ctypes.sizeof(PMC)
        handle = ctypes.windll.kernel32.GetCurrentProcess()
        ok = ctypes.windll.psapi.GetProcessMemoryInfo(
            handle, ctypes.byref(pmc), pmc.cb)
        if not ok:
            raise OSError("GetProcessMemoryInfo failed")
        return int(pmc.PeakWorkingSetSize)
    import resource
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return int(peak if sys.platform == "darwin" else peak * 1024)

database.init_db(os.path.join(work, "live.db"))
database.add_note(2, "live", "body", [])
before = peak_bytes()
database.restore_backup_file(path)
after = peak_bytes()
titles = [n["title"] for n in database.list_notes()]
print(f"DELTA_BYTES={after-before} TITLES={titles}")
"""
    backend_dir = os.path.join(os.path.dirname(__file__), "..")
    # 256MiB 合成库不能放 /tmp（可能是小 tmpfs），放主盘临时目录，
    # 测完回收。
    import shutil
    import tempfile as tempfile_mod
    work = tempfile_mod.mkdtemp(
        prefix=".tmp-large-backup-",
        dir=os.path.abspath(os.path.join(backend_dir, "..")))
    try:
        gen = subprocess.run(
            [sys.executable, "-c", gen_script,
             os.path.abspath(backend_dir), work],
            capture_output=True, text=True, encoding="utf-8",
             errors="replace", timeout=300)
        assert gen.returncode == 0, gen.stderr[-2000:]
        gen_out = gen.stdout.strip()
        path = gen_out.split("PATH=")[1].split()[0]
        size = int(gen_out.split("SIZE=")[1].split()[0])
        proc = subprocess.run(
            [sys.executable, "-c", restore_script,
             os.path.abspath(backend_dir), work, path],
            capture_output=True, text=True, encoding="utf-8",
             errors="replace", timeout=300)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    assert proc.returncode == 0, proc.stderr[-2000:]
    out = proc.stdout.strip()
    delta = int(out.split("DELTA_BYTES=")[1].split()[0])
    assert size >= 256 * 1024 * 1024
    assert "big-backup" in out
    assert delta < 128 * 1024 * 1024, out
