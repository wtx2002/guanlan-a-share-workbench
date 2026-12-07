"""Engineering-debt fixes: Alembic, persistence, downside switch,
SSE, backup/restore, watchlist, collection batching."""
import os
import re
import sqlite3
import sys
import tempfile
from datetime import datetime
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["GUANLAN_NO_COLLECT"] = "1"
os.environ["GUANLAN_DB"] = os.path.join(
    os.path.dirname(__file__), "test_guanlan.db")

from fastapi.testclient import TestClient  # noqa: E402

from app import database, main  # noqa: E402
from app.services import events as event_bus  # noqa: E402
from app.services.anomaly import detect  # noqa: E402
from app.sources import sina  # noqa: E402


def stock(code="600000", price=10.0, pct=0.0, amount=0.0, high=10.0):
    return {"code": code, "symbol": "sh" + code, "name": "测试股份",
            "price": price, "pct": pct, "amount": amount, "high": high}


def fresh_db():
    path = tempfile.mktemp(suffix=".db")
    database.init_db(path)
    return path


def test_alembic_migration_creates_all_tables_and_version():
    path = fresh_db()
    conn = sqlite3.connect(path)
    tables = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"settings", "app_state", "alert_cooldowns", "watchlist",
            "alembic_version"} <= tables
    version = conn.execute("SELECT version_num FROM alembic_version").fetchone()
    assert version[0] == "0017_acceptance_reports"
    assert "picks_snapshots" in tables
    assert "price_alerts" in tables
    # Re-running init (upgrade head again) is a no-op, not an error.
    database.init_db(path)


def test_alembic_upgrade_on_pre_alembic_db():
    path = tempfile.mktemp(suffix=".db")
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE notes(id INTEGER PRIMARY KEY AUTOINCREMENT,"
                 " ts INTEGER, title TEXT, body TEXT, tags TEXT)")
    conn.execute("INSERT INTO notes(ts,title,body,tags) VALUES(1,'旧','x','[]')")
    conn.commit(); conn.close()
    database.init_db(path)  # must not drop existing data
    assert database.list_notes()[0]["title"] == "旧"
    assert database.get_setting("downside_anomaly", False) is False


def test_settings_state_cooldown_watchlist_persist():
    fresh_db()
    database.set_setting("downside_anomaly", True)
    assert database.get_setting("downside_anomaly") is True
    database.save_state("market_summary", {"up": 3000, "down": 2000})
    assert database.load_state("market_summary")["up"] == 3000
    database.save_cooldowns({"stock:600000:surge": 12345})
    assert database.load_cooldowns() == {"stock:600000:surge": 12345}
    database.add_watch("sh600519", "600519", "贵州茅台")
    assert database.list_watchlist()[0]["name"] == "贵州茅台"
    assert database.remove_watch("sh600519") is True
    assert database.list_watchlist() == []


def test_downside_switch_off_by_default_on_when_enabled():
    prev = {"600000": stock(price=10.0, amount=1e8)}
    plunge = {"600000": stock(price=9.6, pct=-4.0, amount=2.5e8)}
    assert detect(prev, plunge, {}, {}, {}, 1000) == ([], {})
    events, _ = detect(prev, plunge, {}, {}, {}, 1000, downside=True)
    assert [e["kind"] for e in events] == ["plunge"]


def test_downside_limit_down_and_broken_board():
    prev = {"600000": stock(price=10.0, pct=-8.0, amount=1e8)}
    curr = {"600000": stock(price=9.0, pct=-10.0, amount=2e8)}
    events, _ = detect(prev, curr, {}, {}, {}, 1000, downside=True)
    assert [e["kind"] for e in events] == ["new_limit_down"]
    prev = {"600000": stock(price=11.0, pct=10.0, amount=1e8, high=11.0)}
    curr = {"600000": stock(price=10.5, pct=5.0, amount=3e8, high=11.0)}
    events, _ = detect(prev, curr, {}, {}, {}, 1000, downside=True)
    assert [e["kind"] for e in events] == ["broken_board"]


def test_downside_sector_plunge():
    prev = {"new_a": {"code": "new_a", "kind": "industry", "name": "行业A",
                      "pct": 1.0, "amount": 1e10, "leader": "龙头",
                      "leader_pct": 5.0}}
    curr = {"new_a": {**prev["new_a"], "pct": 0.0}}
    assert detect({}, {}, prev, curr, {}, 1000)[0] == []
    events, _ = detect({}, {}, prev, curr, {}, 1000, downside=True)
    assert [e["kind"] for e in events] == ["sector_plunge"]


def test_backup_export_restore_roundtrip_and_validation():
    fresh_db()
    database.set_setting("downside_anomaly", True)
    database.add_note(1, "备份测试", "body", [])
    data = database.export_backup_bytes()
    assert data.startswith(b"SQLite format 3")
    database.set_setting("downside_anomaly", False)
    database.restore_backup_bytes(data)
    assert database.get_setting("downside_anomaly") is True
    assert database.list_notes()[0]["title"] == "备份测试"
    for bad in (b"not a db", b"", b"SQLite format 3\x00garbage"):
        try:
            database.validate_backup_bytes(bad)
            raise AssertionError("should have raised")
        except Exception:
            pass


def test_event_bus_pubsub():
    q = event_bus.subscribe()
    try:
        event_bus.publish("anomaly", {"kind": "surge", "code": "600000"})
        kind, payload = q.get(timeout=2)
        assert kind == "anomaly" and payload["code"] == "600000"
    finally:
        event_bus.unsubscribe(q)
    assert event_bus.subscriber_count() == 0


def test_batch_defaults_800x16(monkeypatch):
    seen = {}

    def fake_fetch(url, timeout=12, encoding="gbk"):
        seen.setdefault("urls", []).append(url)
        syms = url.split("list=")[1].split(",")
        fields = ",".join(["测试", "10", "10", "10.5", "10.6", "9.9"]
                          + ["0"] * 24 + ["2026-12-04", "10:00:00", "00"])
        return "\n".join(f'var hq_str_{s}="{fields}";' for s in syms)

    monkeypatch.setattr(sina, "fetch_text", fake_fetch)
    symbols = [{"symbol": f"sh600{i:03d}", "code": f"600{i:03d}",
                "name": "测试"} for i in range(1601)]
    rows = sina.fetch_quotes_batch(symbols)
    assert len(rows) == 1601
    assert len(seen["urls"]) == 3  # 800 + 800 + 1


def test_settings_watchlist_backup_sse_api():
    with TestClient(main.app) as client:
        r = client.get("/api/v1/settings")
        assert r.status_code == 200
        assert r.json()["downside_anomaly"] is False  # default off
        r = client.put("/api/v1/settings", json={"downside_anomaly": True})
        assert r.json()["downside_anomaly"] is True
        r = client.put("/api/v1/settings", json={"downside_anomaly": False})
        assert r.json()["downside_anomaly"] is False

        r = client.post("/api/v1/watchlist",
                        json={"symbol": "sh600519", "name": "贵州茅台"})
        assert r.status_code == 200
        items = client.get("/api/v1/watchlist").json()["items"]
        assert any(i["code"] == "600519" for i in items)
        assert client.delete("/api/v1/watchlist/sh600519").status_code == 200

        r = client.get("/api/v1/system/backup")
        assert r.status_code == 200
        assert r.content.startswith(b"SQLite format 3")
        # Filename stamp is Asia/Shanghai even on UTC hosts.
        m = re.search(r"guanlan-backup-(\d{8}-\d{6})\.db",
                      r.headers["content-disposition"])
        assert m, r.headers["content-disposition"]
        stamp = datetime.strptime(m.group(1), "%Y%m%d-%H%M%S").replace(
            tzinfo=ZoneInfo("Asia/Shanghai"))
        delta = abs((datetime.now(ZoneInfo("Asia/Shanghai"))
                     - stamp).total_seconds())
        assert delta < 300, (m.group(1), delta)
        r = client.post("/api/v1/system/restore", content=b"junk")
        assert r.status_code == 400
        r = client.post("/api/v1/system/restore",
                        content=database.export_backup_bytes())
        assert r.status_code == 200 and r.json()["ok"] is True

        assert client.get("/api/v1/market/history").status_code == 200
        with client.stream("GET", "/api/v1/stream") as resp:
            assert resp.status_code == 200
            assert "text/event-stream" in resp.headers["content-type"]
            first = next(resp.iter_lines())
            assert first.startswith("event: market")
