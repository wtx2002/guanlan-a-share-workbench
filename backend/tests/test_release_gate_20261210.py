"""发布门禁查真状态（2026-12-10 优化第4项）。

报告称数据库不可用时自检返回 HTTP 200、正文 ok=false，Docker
烟测只看 HTTP（curl -f）必然假绿。修后三层分开判：
live（进程活着）/ ready（应用可用=数据库正常，503 拦发布）/
gate（ready + 盘中行情够新；休市不因没新报价误报）。
另加 Windows 兼容静态守卫：resource/fcntl 等 POSIX-only 模块
不得在模块顶层无条件导入（Windows 两个 Pytest 任务同因失败）。
"""
import ast
import os
import sys
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["GUANLAN_NO_COLLECT"] = "1"
os.environ.setdefault("GUANLAN_DB", os.path.join(
    os.path.dirname(__file__), "test_guanlan.db"))

from fastapi.testclient import TestClient

from app import database, main
from app.services import ops
from app.services.market import MarketState

TZ = ZoneInfo("Asia/Shanghai")
# 2026-12-10 周四交易日；2026-12-12 周六休市。
TRADING_10AM = datetime(2026, 12, 10, 10, 0, tzinfo=TZ)
SATURDAY_10AM = datetime(2026, 12, 12, 10, 0, tzinfo=TZ)


def _state(role="collector", collecting=True, quote_time=None):
    state = MarketState()
    state.collector_role = role
    state.collecting = collecting
    state.quote_time = quote_time
    state.updated_at = quote_time
    return state


def test_database_dead_blocks_release_but_process_live(monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("database unavailable")

    with TestClient(main.app) as client:
        monkeypatch.setattr(database, "table_counts", boom)
        monkeypatch.setattr(database, "health_rows", boom)
        # 进程活着：live 不碰数据库，仍 200。
        live = client.get("/api/v1/system/live")
        assert live.status_code == 200 and live.json()["live"] is True
        # 应用不可用：自检/ready/gate 一律 503，curl -f 烟测失败。
        for path in ("/api/v1/system/selftest",
                     "/api/v1/system/ready",
                     "/api/v1/system/gate"):
            r = client.get(path)
            assert r.status_code == 503, path
            body = r.json()
            gate = body.get("gate", body)
            assert gate["ready"] is False
            assert "database" in gate["blocking"]
        # 正文仍带诊断细节，不是空错误页。
        checks = {c["name"]: c for c in
                  client.get("/api/v1/system/selftest").json()["checks"]}
        assert checks["database"]["ok"] is False


def test_ready_and_gate_pass_when_database_ok():
    with TestClient(main.app) as client:
        # 烟测同款环境：采集禁用，ready/gate 应通过（新鲜度豁免明示）。
        ready = client.get("/api/v1/system/ready")
        assert ready.status_code == 200 and ready.json()["ready"] is True
        gate = client.get("/api/v1/system/gate")
        assert gate.status_code == 200 and gate.json()["ok"] is True
        assert client.get("/api/v1/system/selftest").status_code == 200


def test_intraday_stale_quotes_block_gate_not_ready(tmp_path):
    database.init_db(str(tmp_path / "t.db"))
    stale = (TRADING_10AM - timedelta(days=1)).isoformat()
    gate = ops.release_gate(_state(quote_time=stale),
                            now_ts=TRADING_10AM.timestamp())
    assert gate["live"] is True and gate["ready"] is True
    assert gate["fresh"] is False and gate["fresh_required"] is True
    assert gate["ok"] is False
    assert gate["blocking"] == ["quotes_freshness"]


def test_intraday_fresh_quotes_pass_gate(tmp_path):
    database.init_db(str(tmp_path / "t.db"))
    fresh = (TRADING_10AM - timedelta(seconds=30)).isoformat()
    gate = ops.release_gate(_state(quote_time=fresh),
                            now_ts=TRADING_10AM.timestamp())
    assert gate["fresh"] is True and gate["ok"] is True
    assert gate["blocking"] == []


def test_off_hours_and_holiday_stale_quotes_do_not_block(tmp_path):
    database.init_db(str(tmp_path / "t.db"))
    stale = (TRADING_10AM - timedelta(days=1)).isoformat()
    evening = datetime(2026, 12, 10, 20, 0, tzinfo=TZ)
    for now in (evening, SATURDAY_10AM):
        gate = ops.release_gate(
            _state(collecting=False, quote_time=stale),
            now_ts=now.timestamp())
        assert gate["fresh_required"] is False, now
        assert gate["ok"] is True, now
    # 休市且完全没有报价快照：同样不误报。
    gate = ops.release_gate(
        _state(collecting=False, quote_time=None),
        now_ts=SATURDAY_10AM.timestamp())
    assert gate["ok"] is True


def test_disabled_collector_waives_freshness_explicitly(tmp_path):
    # CI 烟测 GUANLAN_NO_COLLECT=1：盘中也通过，但豁免必须明说，
    # 新鲜度如实报告为 False，不假绿。
    database.init_db(str(tmp_path / "t.db"))
    gate = ops.release_gate(
        _state(role="disabled", collecting=False, quote_time=None),
        now_ts=TRADING_10AM.timestamp())
    assert gate["ready"] is True and gate["ok"] is True
    assert gate["fresh"] is False and gate["fresh_required"] is False
    assert gate["fresh_waiver"] and "禁用" in gate["fresh_waiver"]


def test_readonly_intraday_stale_still_blocks(tmp_path):
    # 只读 worker 盘中拿旧报价不是豁免理由（采集停摆要拦）。
    database.init_db(str(tmp_path / "t.db"))
    stale = (TRADING_10AM - timedelta(days=1)).isoformat()
    gate = ops.release_gate(
        _state(role="readonly", collecting=False, quote_time=stale),
        now_ts=TRADING_10AM.timestamp())
    assert gate["ok"] is False
    assert gate["blocking"] == ["quotes_freshness"]


def test_no_unconditional_posix_only_imports():
    """Windows 无 resource/fcntl/pwd/grp/termios：只能在平台分支
    或函数内导入，模块顶层无条件导入会让 Windows Pytest 全灭。"""
    posix_only = {"resource", "fcntl", "pwd", "grp", "termios", "pty"}
    root = os.path.join(os.path.dirname(__file__), "..")
    offenders = []
    for base in ("app", "tests"):
        for dirpath, _dirs, files in os.walk(os.path.join(root, base)):
            for name in files:
                if not name.endswith(".py"):
                    continue
                path = os.path.join(dirpath, name)
                with open(path, encoding="utf-8") as f:
                    tree = ast.parse(f.read(), filename=path)
                for node in tree.body:  # 仅顶层语句
                    mods = []
                    if isinstance(node, ast.Import):
                        mods = [a.name.split(".")[0] for a in node.names]
                    elif isinstance(node, ast.ImportFrom) and node.module:
                        mods = [node.module.split(".")[0]]
                    bad = posix_only & set(mods)
                    if bad:
                        offenders.append(f"{path}: {sorted(bad)}")
    assert offenders == []
