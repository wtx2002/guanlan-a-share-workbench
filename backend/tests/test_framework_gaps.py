"""Framework-gap regressions: strict snapshot gate + locked paging,
first-seen evidence replay, raw-price backtest execution with
date-matched rules, KB book import/versioned index/citations."""
import base64
import json
import zlib
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from app import database
from app.services import backtest as bt
from app.services import evidence as ev
from app.services import kb_import
from app.services import snapshot as snap
from app.sources import sina

TZ = ZoneInfo("Asia/Shanghai")


def _rows(n, start=0):
    return [{"symbol": f"sh{start + i:06d}", "code": f"{start + i:06d}",
             "name": f"股{i}", "price": 10.0, "pct": 1.0,
             "amount": 1e8, "quote_time": "2026-12-03 10:00:00"}
            for i in range(n)]


# ---- 1) snapshot strictness + locked paging ----

def test_95_of_100_rejected():
    expected = _rows(100)
    report = snap.validate_snapshot(
        expected[:95], expected_symbols=expected,
        collected_at=datetime(2026, 12, 3, 10, 0, tzinfo=TZ))
    assert not report["ok"]
    assert report["completeness"] == "rejected"
    assert report["missing"] == 5
    assert "missing_batch:5" in report["reasons"]


def test_single_duplicate_or_extra_rejected():
    rows = _rows(100)
    assert not snap.validate_snapshot(
        rows + rows[:1], expected_symbols=rows)["ok"]
    assert not snap.validate_snapshot(
        rows + _rows(1, start=900000), expected_symbols=rows)["ok"]
    assert snap.validate_snapshot(
        rows, expected_symbols=rows)["completeness"] == "complete"


def _fake_node(monkeypatch, total=250, drift=False, count_drift=False):
    calls = {"count": 0, "page1": 0}

    def fake_fetch(url, timeout=12, encoding="gbk"):
        if "getHQNodeStockCount" in url:
            calls["count"] += 1
            return str(total + (1 if count_drift
                                 and calls["count"] > 1 else 0))
        page = int(url.split("page=")[1].split("&")[0])
        if page == 1:
            calls["page1"] += 1
        start = (page - 1) * 100
        n = min(100, total - start)
        rows = [{"symbol": f"sh{start + i:06d}",
                 "code": f"{start + i:06d}", "name": "x",
                 "trade": 10, "changepercent": 1, "amount": 1}
                for i in range(n)]
        if drift and page == 2:
            rows[0] = dict(rows[0], symbol="sh000000",
                           code="000000")  # repeats page 1 identity
        if drift and page == 1 and calls["page1"] > 1:
            rows[0] = dict(rows[0], symbol="sh999999", code="999999")
        return json.dumps(rows)

    monkeypatch.setattr(sina, "fetch_text", fake_fetch)


def test_paging_locked_same_snapshot(monkeypatch):
    _fake_node(monkeypatch)
    rows, total = sina.fetch_symbol_list_checked("hs_a")
    assert total == 250 and len(rows) == 250
    assert len({r["symbol"] for r in rows}) == 250


def test_paging_drift_rejected(monkeypatch):
    _fake_node(monkeypatch, drift=True)
    with pytest.raises(RuntimeError, match="drift"):
        sina.fetch_symbol_list_checked("hs_a")


def test_paging_count_drift_rejected(monkeypatch):
    _fake_node(monkeypatch, count_drift=True)
    with pytest.raises(RuntimeError, match="drift"):
        sina.fetch_symbol_list_checked("hs_a")


# ---- 2) first-seen evidence replay ----

def test_late_seen_item_excluded_from_earlier_replay():
    item = {"text": "某公司获大额订单", "time": "2026-12-03 14:30:00",
            "first_seen_at": "2026-12-03 15:30:00",
            "credibility": "media", "score": 6}
    assert ev.as_of_filter([item], "2026-12-03 15:00:00") == []
    assert ev.as_of_filter([item], "2026-12-03 15:30:00") == [item]
    assert ev.effective_time(item).hour == 15


def test_news_scores_respects_first_seen():
    from app.services import ai_analysis as ai
    stocks = [{"code": "600601", "name": "方正科技", "price": 10.0}]
    item = {"text": "方正科技获重大合同订单", "time": "2026-12-03 14:30:00",
            "first_seen_at": "2026-12-03 15:30:00",
            "credibility": "official", "score": 8,
            "stocks": [{"symbol": "sh600601", "name": "方正科技"}]}
    at15 = ai.news_scores([item], stocks,
                          now=datetime(2026, 12, 3, 15, 0, tzinfo=TZ))
    assert at15.get("600601", {}).get("score", 0) == 0
    at16 = ai.news_scores([item], stocks,
                          now=datetime(2026, 12, 3, 16, 0, tzinfo=TZ))
    assert at16["600601"]["score"] > 0


def test_first_seen_persisted(tmp_path):
    database.init_db(str(tmp_path / "t.db"))
    item = {"hash": "h1", "source": "sina", "score": 5,
            "text": "x", "time": "2026-12-03 14:30:00"}
    ts = int(datetime(2026, 12, 3, 15, 30, tzinfo=TZ).timestamp())
    assert database.save_news(ts, item)
    assert database.news_first_seen("h1") == "2026-12-03 15:30:00"
    # Re-save later does not move first-seen.
    assert not database.save_news(ts + 3600, item)
    assert database.news_first_seen("h1") == "2026-12-03 15:30:00"


# ---- 3) backtest raw execution + date rules ----

def _bars(n=80, adjusted=False, raw=True):
    bars = []
    for i in range(n):
        bar = {"date": f"2026-{(i // 28) + 1:02d}-{(i % 28) + 1:02d}",
               "open": 10.0, "close": 10.0, "high": 10.0, "low": 10.0,
               "volume": 1000}
        if adjusted:
            bar["adjusted"] = True
        if raw:
            bar.update(raw_open=10.0, raw_close=10.0)
        bars.append(bar)
    return bars


def test_adjusted_only_bars_never_fill(monkeypatch):
    bars = _bars(adjusted=True, raw=False)
    monkeypatch.setattr(bt, "_signal",
                        lambda s, b, i, lim=0.1, **kw: i == 60)
    r = bt.run_backtest(bars, "ma_breakout", symbol="sh600601")
    assert r["trades"] == 0 and r["open_position"] is None
    assert r["orders"][0]["status"] == "unfilled"
    assert r["orders"][0]["reason"] == "missing_raw_open"


def test_execution_uses_raw_not_adjusted(monkeypatch):
    bars = _bars(adjusted=True, raw=True)
    for b in bars:  # qfq series halved by a split; raw stays 10
        b.update(open=5.0, close=5.0, high=5.0, low=5.0)
    monkeypatch.setattr(bt, "_signal",
                        lambda s, b, i, lim=0.1, **kw: i == 60)
    r = bt.run_backtest(bars, "ma_breakout", symbol="sh600601")
    assert r["open_position"]["price"] == pytest.approx(10.015, abs=0.01)


def test_limit_ratio_by_date():
    assert bt.limit_ratio("sz300001", "2020-08-21") == 0.10
    assert bt.limit_ratio("sz300001", "2020-08-24") == 0.20
    assert bt.limit_ratio("bj920001", "2021-11-12") == 0.10
    assert bt.limit_ratio("bj920001", "2021-11-15") == 0.30
    assert bt.limit_ratio("sh600601", "2026-12-03", st=True) == 0.05
    assert bt.limit_ratio("sh688001", "2026-12-03") == 0.20


def test_merge_raw_adjusted_missing_date():
    adj = [{"date": "2026-01-05", "open": 5.0, "close": 5.0,
            "high": 5.0, "low": 5.0, "volume": 1, "adjusted": True}]
    merged = bt.merge_raw_adjusted(adj, [])
    assert "raw_open" not in merged[0]
    raw = [dict(adj[0], open=10.0, close=10.0)]
    merged = bt.merge_raw_adjusted(adj, raw)
    assert merged[0]["raw_open"] == 10.0 and merged[0]["open"] == 5.0


def _tencent_qfq_payload(n=60):
    rows = [[f"2026-09-{i % 28 + 1:02d}", "5.0", "5.0", "5.0", "5.0",
             "1000"] for i in range(n)]
    # Unique ascending dates so the raw merge is by real date keys.
    rows = [[f"2026-{9 + i // 28:02d}-{i % 28 + 1:02d}", "5.0", "5.0",
             "5.0", "5.0", "1000"] for i in range(n)]
    return json.dumps({"data": {"sh600601": {"qfqday": rows}}}), rows


def test_fetch_daily_raw_leg_backfilled_from_sina(monkeypatch):
    """Tencent qfq ok but raw leg 501s: Sina unadjusted daily K must
    backfill raw_* by date instead of leaving qfq-only bars (which
    made trend report insufficient_basis_mismatch live)."""
    qfq_text, rows = _tencent_qfq_payload()
    sina_rows = [{"day": r[0], "open": "10.0", "close": "10.0",
                  "high": "10.0", "low": "10.0", "volume": "2000"}
                 for r in rows]

    def fake_fetch(url, timeout=15):
        if "fqkline" in url and url.endswith(",qfq"):
            return qfq_text
        if "fqkline" in url:
            raise OSError("HTTP Error 501: Not Implemented")
        assert "CN_MarketData.getKLineData" in url
        return json.dumps(sina_rows)

    monkeypatch.setattr(bt, "_fetch", fake_fetch)
    sym, bars, source = bt.fetch_daily("sh600601", 60)
    assert sym == "sh600601"
    assert source == "tencent_qfq+sina_raw"
    assert len(bars) == 60
    assert all(b["raw_close"] == 10.0 and b["close"] == 5.0
               and b["raw_source"] == "sina" for b in bars)


def test_fetch_daily_qfq_only_when_sina_also_fails(monkeypatch):
    qfq_text, _ = _tencent_qfq_payload()

    def fake_fetch(url, timeout=15):
        if "fqkline" in url and url.endswith(",qfq"):
            return qfq_text
        raise OSError("HTTP Error 501: Not Implemented")

    monkeypatch.setattr(bt, "_fetch", fake_fetch)
    _, bars, source = bt.fetch_daily("sh600601", 60)
    assert source == "tencent_qfq_only"
    assert all("raw_close" not in b for b in bars)


# ---- 4) KB import / versioned index / citations ----

def test_kb_import_md_citations_and_versions(tmp_path):
    database.init_db(str(tmp_path / "t.db"))
    fmt, chunks, digest = kb_import.parse_document(
        "book.md",
        content_text="# 第一章 趋势\n趋势跟踪要顺势而为，关键点突破确认。\n"
                     "\f# 第二章 风控\n先排雷再谈收益，止损纪律优先。")
    assert fmt == "md" and chunks[0]["chapter"] == "第一章 趋势"
    assert chunks[-1]["page"] == 2
    doc = database.kb_import_document("测试书", "book.md", fmt,
                                      digest, chunks)
    assert doc["version"] == 1 and doc["chunk_count"] == len(chunks)
    hits = database.kb_search_imported("趋势跟踪")
    assert hits and hits[0]["citation"]["document"] == "测试书"
    assert hits[0]["citation"]["page"] == 1
    assert hits[0]["citation"]["chapter"] == "第一章 趋势"
    # Re-import bumps document + index version.
    doc2 = database.kb_import_document("测试书", "book.md", fmt,
                                       digest, chunks)
    assert doc2["version"] == 2
    assert doc2["index_version"] > doc["index_version"]
    rebuilt = database.kb_rebuild_index()
    assert rebuilt["index_version"] > doc2["index_version"]
    assert rebuilt["chunks"] == len(chunks)


def test_kb_import_pdf_text_layer():
    stream = zlib.compress(b"BT (Hello Trend Following) Tj ET")
    pdf = (b"%PDF-1.4\n1 0 obj<</Length " + str(len(stream)).encode()
           + b"/Filter/FlateDecode>>stream\n" + stream
           + b"\nendstream endobj\n%%EOF")
    fmt, chunks, _ = kb_import.parse_document(
        "book.pdf",
        content_base64=base64.b64encode(pdf).decode())
    assert fmt == "pdf"
    assert chunks and chunks[0]["page"] == 1
    assert "Trend" in chunks[0]["text"]


def test_kb_import_rejects_unsupported():
    with pytest.raises(ValueError):
        kb_import.parse_document("book.epub", content_text="x")
    with pytest.raises(ValueError):
        kb_import.parse_document("book.txt", content_text="  ")
