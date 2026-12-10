"""P1 research-evidence as-of accounting (2026-12-10 review).

A 10:00 quote collected at 10:04 must not enter a 10:01 replay;
a 10:00 clarification must not be paired with a 10:30 (or earlier
different-matter) rumor; the preopen briefing refreshes news
before freezing and distinguishes no-news from fetch failure.
"""
import os
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["GUANLAN_NO_COLLECT"] = "1"

import pytest

from app import database
from app.services import briefing
from app.services import evidence as ev
from app.services.market import MarketState

TZ = ZoneInfo("Asia/Shanghai")
DAY = "2026-12-10"


@pytest.fixture()
def tmp_db(tmp_path):
    database.init_db(str(tmp_path / "test.db"))
    yield


def _stock(price):
    return [{"symbol": "sh600519", "code": "600519", "name": "测试股",
             "price": price, "pct": 1.0, "amount": 1e8}]


def _save(snapshot_id, quote_time, price, collected_at):
    assert database.save_market_snapshot(
        snapshot_id, quote_time, _stock(price),
        collected_at=collected_at)


# ---- quote replay: quote_time AND ingested time ----

def test_quote_collected_late_not_in_earlier_replay(tmp_db):
    _save("q0959", f"{DAY} 09:59:00", 9.0, f"{DAY} 09:59:05")
    _save("q1000", f"{DAY} 10:00:00", 10.0, f"{DAY} 10:04:00")
    at1001 = database.get_market_snapshot_as_of(f"{DAY} 10:01:00")
    assert at1001["snapshot_id"] == "q0959"
    assert at1001["available_at"] == f"{DAY} 09:59:05"
    assert at1001["availability_status"] == "known"
    at1004 = database.get_market_snapshot_as_of(f"{DAY} 10:04:00")
    assert at1004["snapshot_id"] == "q1000"
    assert at1004["snapshot"]["available_at"] == f"{DAY} 10:04:00"
    # Intraday points obey the same gate.
    points = database.intraday_stock_series(
        "600519", f"{DAY} 10:01:00")
    assert [p["time"] for p in points] == [f"{DAY} 09:59:00"]
    points = database.intraday_stock_series(
        "600519", f"{DAY} 10:05:00")
    assert [p["time"] for p in points] == [
        f"{DAY} 09:59:00", f"{DAY} 10:00:00"]


def test_quote_missing_collected_uses_created_at_labelled(tmp_db):
    _save("q-missing", f"{DAY} 09:59:00", 9.0, None)
    created = int(datetime(2026, 12, 10, 10, 3, tzinfo=TZ)
                  .timestamp())
    with database._lock:
        database._db().execute(
            "UPDATE market_snapshots SET created_at=?"
            " WHERE snapshot_id='q-missing'", (created,))
        database._db().commit()
    assert database.get_market_snapshot_as_of(
        f"{DAY} 10:01:00") is None
    snap = database.get_market_snapshot_as_of(f"{DAY} 10:03:00")
    assert snap["snapshot_id"] == "q-missing"
    assert snap["availability_status"] == \
        "collected_at_missing_used_created_at"
    assert snap["available_at"] == f"{DAY} 10:03:00"


def test_quote_no_ingested_time_excluded_conservatively(tmp_db):
    _save("q-unknown", f"{DAY} 09:59:00", 9.0, None)
    with database._lock:
        database._db().execute(
            "UPDATE market_snapshots SET created_at=NULL"
            " WHERE snapshot_id='q-unknown'")
        database._db().commit()
    assert database.get_market_snapshot_as_of(
        f"{DAY} 15:00:00") is None
    assert database.intraday_stock_series(
        "600519", f"{DAY} 15:00:00") == []


# ---- evidence replay: ingested/available aliases ----

def test_evidence_ingested_alias_and_iso_format():
    item = {"text": "某公司获订单", "time": f"{DAY} 10:00:00",
            "ingested_at": f"{DAY}T10:04:00+08:00",
            "credibility": "media", "score": 6}
    assert ev.as_of_filter([item], f"{DAY} 10:01:00") == []
    assert ev.as_of_filter([item], f"{DAY} 10:04:00") == [item]
    assert item["availability_status"] == "known"


def test_evidence_missing_ingested_excluded_and_labelled():
    item = {"text": "某公司获订单", "time": f"{DAY} 10:00:00",
            "credibility": "media", "score": 6}
    assert ev.as_of_filter([item], f"{DAY} 10:01:00") == []
    assert item["availability_status"] == \
        "unknown_missing_ingested_time"
    entry = ev.evidence_item(item, 1.0)
    assert entry["first_seen_at"] == ""  # not backfilled from time
    assert entry["availability_status"] == \
        "unknown_missing_ingested_time"


# ---- clarification matching ----

def _rumor(time, text):
    return {"time": time, "first_seen_at": time, "text": text,
            "credibility": "rumor_unverified",
            "stocks": [{"symbol": "sh600519"}]}


def _clarify(time, text):
    return {"time": time, "first_seen_at": time, "text": text,
            "credibility": "company",
            "stocks": [{"symbol": "sh600519"}]}


def test_clarification_not_paired_with_later_rumor():
    items = [
        _rumor(f"{DAY} 10:30:00", "传闻某公司将收购矿山资产"),
        _clarify(f"{DAY} 10:00:00",
                 "某公司澄清：不存在筹划重大资产重组事项"),
    ]
    out = ev.link_clarifications(items)
    assert out[1]["denies_status"] == "unmatched"
    assert "未匹配" in out[1]["denies"]


def test_clarification_not_paired_with_earlier_other_matter():
    items = [
        _rumor(f"{DAY} 09:00:00", "传闻某公司将收购矿山资产"),
        _clarify(f"{DAY} 10:00:00",
                 "某公司澄清：不存在筹划重大资产重组事项"),
    ]
    out = ev.link_clarifications(items)
    assert out[1]["denies_status"] == "unmatched"
    assert "事项不一致" in out[1]["denies"]


def test_clarification_paired_with_earlier_same_matter():
    items = [
        _rumor(f"{DAY} 10:30:00", "传闻某公司将收购矿山资产"),
        _rumor(f"{DAY} 09:00:00", "传闻某公司筹划重大资产重组"),
        _clarify(f"{DAY} 10:00:00",
                 "某公司澄清：不存在筹划重大资产重组事项"),
    ]
    out = ev.link_clarifications(items)
    assert out[2]["denies_status"] == "matched"
    assert "重大资产重组" in out[2]["denies"]


def test_clarification_rumor_seen_late_not_paired():
    rumor = _rumor(f"{DAY} 09:00:00", "传闻某公司筹划重大资产重组")
    rumor["first_seen_at"] = f"{DAY} 10:30:00"
    items = [rumor,
             _clarify(f"{DAY} 10:00:00",
                      "某公司澄清：不存在筹划重大资产重组事项")]
    out = ev.link_clarifications(items)
    assert out[1]["denies_status"] == "unmatched"


# ---- preopen briefing news refresh ----

def _state():
    state = MarketState()
    state.indices = [{"name": "上证指数", "price": 3600.0,
                      "pct": 0.5}]
    return state


def _preopen_now():
    return datetime(2026, 12, 10, 9, 10, tzinfo=TZ)


def test_preopen_refresh_no_new_messages(tmp_db):
    record = briefing.generate(
        _state(), "preopen", now=_preopen_now(), push=False,
        news_fetcher=lambda: ([], {}))
    status = record["payload"]["news_status"]
    assert status["state"] == "no_new_messages"
    assert status["refresh_attempted"] is True
    assert briefing.verify(record) is True


def test_preopen_refresh_fetch_failure_not_no_news(tmp_db):
    def boom():
        raise RuntimeError("source down")
    record = briefing.generate(
        _state(), "preopen", now=_preopen_now(), push=False,
        news_fetcher=boom)
    status = record["payload"]["news_status"]
    assert status["state"] == "fetch_failed"
    assert "不能判定没新消息" in status["label"]
    assert any("快讯状态" in n
               for n in record["payload"]["risk_notes"])


def test_preopen_refresh_merges_new_items(tmp_db):
    item = {"hash": "h-new", "time": f"{DAY} 09:05:00",
            "text": "盘前新消息", "source": "sina", "score": 6,
            "credibility": "media"}
    record = briefing.generate(
        _state(), "preopen", now=_preopen_now(), push=False,
        news_fetcher=lambda: ([item], {}))
    assert record["payload"]["news_status"]["state"] == "ok"
    assert record["payload"]["news_status"]["new_count"] == 1
    assert record["payload"]["news"][0]["text"] == "盘前新消息"
    assert record["payload"]["news"][0]["first_seen_at"] == \
        f"{DAY} 09:10:00"
    # Idempotent: locked briefing is not regenerated/refetched.
    def boom():
        raise AssertionError("must not refetch")
    assert briefing.generate(
        _state(), "preopen", now=_preopen_now(), push=False,
        news_fetcher=boom) is None


def test_build_payload_empty_news_status_unknown(tmp_db):
    payload = briefing.build_payload(
        _state(), "preopen", now=_preopen_now())
    assert payload["news_status"]["state"] == "unknown_empty"
    assert "无法判定" in payload["news_status"]["label"]
