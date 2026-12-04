"""Diagnosis Phase 3: HTTP pool, gb18030, valuation-base cache,
SQLite indexes/pragmas/read-only split, evidence dedupe, TTL
pruning, restore hardening, kb_import decompression caps."""
import inspect
import os
import sqlite3
import sys
import tempfile
import time
import zlib
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["GUANLAN_NO_COLLECT"] = "1"
os.environ["GUANLAN_DB"] = os.path.join(
    os.path.dirname(__file__), "test_guanlan.db")

import httpx  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import config, database, http_client, main  # noqa: E402
from app.services import ai_analysis as ai  # noqa: E402
from app.services import kb_import  # noqa: E402
from app.sources import sina  # noqa: E402

TZ = ZoneInfo("Asia/Shanghai")


def fresh_db():
    path = tempfile.mktemp(suffix=".db")
    database.init_db(path)
    return path


@pytest.fixture(autouse=True)
def _reset_valuation_cache():
    ai.reset_valuation_base_cache()
    yield
    ai.reset_valuation_base_cache()


# ---- HTTP pool + gb18030 ----

def test_http_pool_unified_exit_and_status_raises():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["referer"] = request.headers.get("referer")
        if "boom" in str(request.url):
            return httpx.Response(502, text="bad gateway")
        return httpx.Response(200, content="ok".encode())

    client = httpx.Client(transport=httpx.MockTransport(handler))
    http_client.set_client_for_tests(client)
    try:
        assert http_client.get_text(
            "https://example.test/x", timeout=3,
            headers={"Referer": "https://finance.sina.com.cn/"}) == "ok"
        assert seen["referer"] == "https://finance.sina.com.cn/"
        # urllib raised on HTTP errors; pooled exit must too.
        with pytest.raises(httpx.HTTPStatusError):
            http_client.get_text("https://example.test/boom", timeout=3)
        # POST body passes through (news IRM / LLM transport shape).
        assert http_client.request_text(
            "POST", "https://example.test/x", data=b"a=1") == "ok"
    finally:
        http_client.set_client_for_tests(None)
        client.close()


def test_sina_fetch_text_gb18030_rare_char():
    assert inspect.signature(sina.fetch_text).parameters[
        "encoding"].default == "gb18030"
    rare = "𤨣"  # outside GBK, encodable in gb18030
    payload = f'var hq_str_sh600000="{rare}股份,10,10,10,10,10,0,0,100,1000";'
    client = httpx.Client(transport=httpx.MockTransport(
        lambda req: httpx.Response(
            200, content=payload.encode("gb18030"))))
    http_client.set_client_for_tests(client)
    try:
        text = sina.fetch_text("https://hq.sinajs.cn/list=sh600000")
    finally:
        http_client.set_client_for_tests(None)
        client.close()
    assert rare in text
    rows = sina.parse_hq_batch(text)
    assert rows[0]["volume"] == 100  # parts[8] shares, for turnover


# ---- valuation-base intraday cache ----

def _base_row(**kw):
    row = {"symbol": "sz000001", "code": "000001", "name": "测试股",
           "price": 10.0, "turnover": 3.5, "per": 12.0, "pb": 1.5,
           "mktcap": 6e7, "nmc": 4e7}
    row.update(kw)
    return row


def _batch_row(**kw):
    row = {"symbol": "sz000001", "code": "000001", "name": "测试股",
           "price": 11.0, "amount": 4.4e9, "volume": 4e8,
           "quote_time": "2026-12-03 10:00:00"}
    row.update(kw)
    return row


def test_derive_valuation_rows_scales_with_live_price():
    rows = ai.derive_valuation_rows(
        [_base_row()], [_batch_row()],
        base_observed_at="2026-12-03T09:31:00+08:00")
    row = rows[0]
    assert row["per"] == pytest.approx(13.2)
    assert row["pb"] == pytest.approx(1.65)
    assert row["mktcap"] == pytest.approx(6.6e7)
    assert row["nmc"] == pytest.approx(4.4e7)
    # float shares = 4e7万*1e4/10 = 4e10; 4e8/4e10 = 1.0%
    assert row["turnover"] == pytest.approx(1.0)
    assert row["valuation_base_observed_at"].startswith("2026-12-03")
    # No volume: amount/(price*float shares) VWAP approximation.
    row2 = ai.derive_valuation_rows(
        [_base_row()], [_batch_row(volume=0)])[0]
    assert row2["turnover"] == pytest.approx(
        4.4e9 / (11.0 * 4e10) * 100)


def test_fetch_supplement_caches_base_for_the_day(monkeypatch):
    calls = []

    def fake_fetch(node="hs_a"):
        calls.append(node)
        return [_base_row()], 1

    monkeypatch.setattr(sina, "fetch_symbol_list_checked", fake_fetch)
    now = datetime(2026, 12, 3, 9, 31, tzinfo=TZ)
    rows, status = ai._fetch_supplement([_batch_row()], now=now)
    assert len(calls) == 1
    assert rows[0]["per"] == 12.0  # first fetch: observed as-is
    assert status["valuation_base"]["derived"] is False
    # 60s later: derived from base + live price, no re-crawl.
    rows, status = ai._fetch_supplement(
        [_batch_row()], now=now + timedelta(seconds=60))
    assert len(calls) == 1
    assert rows[0]["per"] == pytest.approx(13.2)
    assert status["valuation_base"]["cached"] is True
    assert status["valuation_base"]["derived"] is True
    assert "推算" in status["valuation_base"]["note"]
    # Provenance marks the derived fill with the base time.
    enriched = ai.enrich_missing_fields([_batch_row()], rows)[0]
    prov = enriched["field_provenance"]["per"]
    assert prov["derived_from_valuation_base"] is True
    assert prov["base_observed_at"]
    # Next calendar day refetches the base.
    ai._fetch_supplement([_batch_row()],
                         now=now + timedelta(days=1))
    assert len(calls) == 2


def test_fetch_supplement_failure_not_cached(monkeypatch):
    calls = []

    def boom(node="hs_a"):
        calls.append(node)
        raise RuntimeError("down")

    monkeypatch.setattr(sina, "fetch_symbol_list_checked", boom)
    rows, status = ai._fetch_supplement([_batch_row()])
    assert rows is None and status["ok"] is False
    ai._fetch_supplement([_batch_row()])
    assert len(calls) == 2  # retry next board, failure not cached


# ---- SQLite: indexes, pragmas, read-only split, dedupe ----

def test_migration_0011_indexes_and_pragmas():
    path = fresh_db()
    conn = sqlite3.connect(path)
    indexes = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='index'")}
    assert {"idx_anomaly_events_ts", "idx_anomaly_events_code_ts",
            "idx_anomaly_events_kind_ts", "idx_news_events_ts",
            "idx_kb_chunks_document", "idx_kb_index_terms_chunk",
            "uq_evidence_archive_symbol_hash"} <= indexes
    version = conn.execute(
        "SELECT version_num FROM alembic_version").fetchone()[0]
    assert version == "0011_indexes_ttl_dedupe"
    conn.close()
    main_conn = database._db()
    assert main_conn.execute(
        "PRAGMA busy_timeout").fetchone()[0] == 10000
    assert main_conn.execute(
        "PRAGMA synchronous").fetchone()[0] == 1  # NORMAL
    assert main_conn.execute(
        "PRAGMA journal_mode").fetchone()[0].lower() == "wal"


def test_readonly_connection_serves_reads_and_rejects_writes():
    fresh_db()
    database.add_note(1, "只读测试", "body", [])
    assert database.list_notes()[0]["title"] == "只读测试"
    ro = database._read_conn()
    assert ro is not None and ro is not database._db()
    assert ro.execute("PRAGMA query_only").fetchone()[0] == 1
    assert ro.execute("PRAGMA busy_timeout").fetchone()[0] == 10000
    with pytest.raises(sqlite3.Error):
        ro.execute("INSERT INTO notes(ts,title,body,tags)"
                   " VALUES(1,'x','y','[]')")


def test_evidence_archive_dedupes_by_symbol_and_hash():
    fresh_db()
    first = database.save_evidence_archive(
        "report", "sz002439", "2026-12-03 15:00:00", "snap1",
        "v1", "c1", "hash-a", {"x": 1})
    again = database.save_evidence_archive(
        "report", "sz002439", "2026-12-03 15:05:00", "snap2",
        "v1", "c1", "hash-a", {"x": 1})
    other = database.save_evidence_archive(
        "report", "sh600601", "2026-12-03 15:00:00", "snap1",
        "v1", "c1", "hash-a", {"x": 1})
    assert again == first and other != first
    assert database.table_counts()["evidence_archive"] == 2


def test_anomaly_days_sql_aggregation():
    fresh_db()
    base = int(datetime(2026, 12, 3, 10, 0, tzinfo=TZ).timestamp())
    for ts in (base, base + 3600, base - 86400):
        database.save_anomaly(ts, {"kind": "surge", "code": "600000"})
    assert database.anomaly_days(limit=30) == [
        {"date": "2026-12-03", "count": 2},
        {"date": "2026-12-02", "count": 1}]


# ---- TTL pruning ----

def test_prune_expired_configurable_and_disableable():
    fresh_db()
    now = int(datetime(2026, 12, 3, 15, 0, tzinfo=TZ).timestamp())
    old, new = now - 100 * 86400, now - 86400
    for ts in (old, new):
        database.save_anomaly(ts, {"kind": "surge", "code": "600000"})
        database.save_news(ts, {"source": "sina", "score": 5,
                                "text": f"t{ts}", "hash": f"h{ts}"})
    database.save_collector_round({"date": "2026-08-01",
                                   "started_at": "2026-08-01T09:30:00"})
    database.save_collector_round({"date": "2026-12-03",
                                   "started_at": "2026-12-03T09:30:00"})
    deleted = database.prune_expired(
        now_ts=now, anomaly_days=90, news_days=90,
        collector_rounds_days=90)
    assert deleted == {"anomaly_events": 1, "news_events": 1,
                       "collector_rounds": 1}
    counts = database.table_counts()
    assert counts["anomaly_events"] == 1
    assert counts["news_events"] == 1
    assert counts["collector_rounds"] == 1
    # <=0 disables: even ancient rows survive.
    database.save_anomaly(old, {"kind": "surge", "code": "600000"})
    deleted = database.prune_expired(
        now_ts=now, anomaly_days=0, news_days=0,
        collector_rounds_days=0)
    assert not any(deleted.values())
    assert database.table_counts()["anomaly_events"] == 2
    assert config.ANOMALY_RETENTION_DAYS > 0


def test_collector_prunes_once_per_day(monkeypatch):
    from app import collector as collector_mod
    calls = []
    monkeypatch.setattr(database, "prune_expired",
                        lambda: calls.append(1) or {})
    coll = collector_mod.Collector(state=object())
    coll._prune_expired_daily()
    coll._prune_expired_daily()
    assert len(calls) == 1


# ---- restore hardening ----

def _backup_with_schema(sql):
    fresh_db()
    database.add_note(1, "备份", "body", [])
    path = tempfile.mktemp(suffix=".db")
    with open(path, "wb") as f:
        f.write(database.export_backup_bytes())
    conn = sqlite3.connect(path)
    conn.execute(sql)
    conn.commit()
    conn.close()
    with open(path, "rb") as f:
        return f.read()


def test_restore_rejects_oversize_trigger_and_view():
    fresh_db()
    data = database.export_backup_bytes()
    with pytest.raises(ValueError, match="too large"):
        database.validate_backup_bytes(data, max_bytes=1024)
    with pytest.raises(ValueError, match="too large"):
        database.restore_backup_bytes(data, max_bytes=1024)
    trig = _backup_with_schema(
        "CREATE TRIGGER evil AFTER INSERT ON notes"
        " BEGIN SELECT 1; END")
    with pytest.raises(ValueError, match="forbidden schema"):
        database.validate_backup_bytes(trig)
    view = _backup_with_schema(
        "CREATE VIEW v_notes AS SELECT * FROM notes")
    with pytest.raises(ValueError, match="forbidden schema"):
        database.restore_backup_bytes(view)


def test_restore_api_413_over_cap(monkeypatch):
    monkeypatch.setattr(config, "RESTORE_MAX_BYTES", 10)
    with TestClient(main.app) as client:
        r = client.post("/api/v1/system/restore", content=b"x" * 100)
        assert r.status_code == 413


# ---- kb_import caps + formal deps ----

def test_kb_inflate_capped_and_bomb_stream_skipped():
    bomb = zlib.compress(b"A" * (kb_import.MAX_STREAM_BYTES + 1))
    with pytest.raises(ValueError, match="cap"):
        kb_import._inflate_capped(bomb)
    assert kb_import._inflate_capped(zlib.compress(b"hi")) == b"hi"
    pdf = (b"%PDF-1.4\n1 0 obj<</Length 9>>stream\n" + bomb
           + b"\nendstream endobj\n%%EOF")
    # Bomb stream skipped; no chunks, no OOM, caller reports empty.
    assert kb_import.parse_pdf(pdf) == []


def test_kb_pdf_size_cap(monkeypatch):
    monkeypatch.setattr(kb_import, "MAX_PDF_BYTES", 10)
    with pytest.raises(ValueError, match="too large"):
        kb_import.parse_pdf(b"%PDF-1.4" + b"x" * 100)


def test_requirements_declare_httpx_and_pypdf():
    # encoding explicit: requirements.txt has Chinese comments and the
    # Windows default locale encoding (cp1252) cannot decode them.
    with open(os.path.join(os.path.dirname(__file__), "..",
                           "requirements.txt"), encoding="utf-8") as f:
        req = f.read()
    assert any(line.startswith("httpx") for line in req.splitlines())
    assert any(line.startswith("pypdf") for line in req.splitlines())
    assert time.time() > 0  # keep time import honest
