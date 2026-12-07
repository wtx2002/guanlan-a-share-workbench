"""Version-bound performance, imported docs in card/report,
score out-of-sample validation, collector acceptance metrics."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["GUANLAN_NO_COLLECT"] = "1"
os.environ["GUANLAN_DB"] = os.path.join(
    os.path.dirname(__file__), "test_guanlan.db")

from app import database
from app.services import acceptance, analysis_card, kb_import, picks_history, score_validation


def _picks(items):
    return {"short": items, "long": [], "scoring_version": "v2",
            "snapshot_id": "s", "as_of": "2026-12-03 10:00:00"}


# ---- 1) performance bound to board version ----

def test_performance_version_1_vs_2(tmp_path):
    database.init_db(str(tmp_path / "t.db"))
    picks_history.save_all(_picks([
        {"code": "000001", "symbol": "sz000001", "name": "甲",
         "price": 10.0, "score": 70, "pct": 1.0}]), date="2026-12-03")
    picks_history.save_all(_picks([
        {"code": "000002", "symbol": "sz000002", "name": "乙",
         "price": 20.0, "score": 80, "pct": 2.0}]), date="2026-12-03")
    kw = dict(prices_by_code={"000001": [11.0] * 20,
                              "000002": [18.0] * 20},
              benchmark_entry_price=100.0,
              benchmark_prices=[100.0] * 20)
    v1 = picks_history.board_performance(
        "short", "2026-12-03", version=1, **kw)
    v2 = picks_history.board_performance(
        "short", "2026-12-03", version=2, **kw)
    latest = picks_history.board_performance("short", "2026-12-03", **kw)
    assert v1["version"] == 1 and v2["version"] == 2
    assert v1["version_id"] != v2["version_id"]
    assert [i["code"] for i in v1["items"]] == ["000001"]
    assert [i["code"] for i in v2["items"]] == ["000002"]
    assert v1["items"][0]["horizons"]["1"]["return_pct"] == 10.0
    assert v2["items"][0]["horizons"]["1"]["return_pct"] == -10.0
    assert latest["version"] == 2  # default stays latest
    assert picks_history.board_performance(
        "short", "2026-12-03", version=99, **kw) is None


def test_performance_api_version_param(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app.api import research
    from app.main import app
    database.init_db(str(tmp_path / "t.db"))
    picks_history.save_all(_picks([
        {"code": "000001", "symbol": "sz000001", "name": "甲",
         "price": 10.0, "score": 70}]), date="2026-12-03")
    picks_history.save_all(_picks([
        {"code": "000002", "symbol": "sz000002", "name": "乙",
         "price": 20.0, "score": 80}]), date="2026-12-03")
    monkeypatch.setattr(
        research, "DAILY_FETCHER",
        lambda s, c: (_ for _ in ()).throw(RuntimeError("no net")))
    client = TestClient(app)
    r = client.get("/api/v1/research/picks/performance", params={
        "board": "short", "date": "2026-12-03", "version": 1,
        "prices": '{"000001":[11,11,11,11,11]}',
        "benchmark_entry_price": 100,
        "benchmark_prices": "100,100,100,100,100"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["version"] == 1 and body["version_id"]
    assert [i["code"] for i in body["items"]] == ["000001"]


# ---- 2) imported documents into card + report ----

def test_imported_doc_matched_and_cited(tmp_path):
    database.init_db(str(tmp_path / "t.db"))
    fmt, chunks, digest = kb_import.parse_document(
        "book.md",
        content_text="# 第一章 趋势\n趋势跟踪要顺势而为，关键点突破确认。\n"
                     "\f# 第二章 风控\n先排雷再谈收益，止损纪律优先。")
    database.kb_import_document("测试书", "book.md", fmt, digest, chunks)
    news = [{"text": "公司宣布趋势跟踪系统上线",
             "time": "2026-12-03 10:00:00", "score": 5,
             "credibility": "media", "stocks": []}]
    hits = database.kb_match_imported(news[0]["text"])
    assert hits and hits[0]["citation"]["chapter"] == "第一章 趋势"
    assert hits[0]["citation"]["page"] == 1
    assert hits[0]["citation"]["doc_version"] == 1
    # Unrelated text does not drag chapters in.
    assert database.kb_match_imported("天气预报明天多云转晴") == []

    quote = {"symbol": "sz000001", "code": "000001", "name": "甲",
             "price": 10.0, "pct": 1.0, "amount": 5e8,
             "high": 10.2, "low": 9.8}
    card = analysis_card.build_card(quote, news=news,
                                    imported_docs=hits)
    doc_ev = [e for e in card["evidence"]
              if e["kind"] == "imported_document"]
    assert doc_ev and doc_ev[0]["citation"]["document"] == "测试书"
    assert "第一章 趋势" in doc_ev[0]["text"]
    assert "文档版本v1" in doc_ev[0]["text"]
    assert card["knowledge"]["imported"][0]["citation"]["page"] == 1
    report = analysis_card.build_report(card)
    body = "\n".join(s["body"] for s in report["sections"])
    assert "导入资料引用" in body and "《测试书》" in body
    assert f"[{doc_ev[0]['id']}]" in body


# ---- 3) score out-of-sample validation ----

def _synthetic_daily(prices):
    """prices: {symbol: {date: close}} -> fetcher."""
    def fetcher(symbol, count):
        bars = [{"date": d, "close": c, "raw_close": c}
                for d, c in sorted(prices.get(symbol, {}).items())]
        if not bars:
            raise RuntimeError(f"no bars {symbol}")
        return symbol, bars, "synthetic"
    return fetcher


def test_score_validation_synthetic(tmp_path):
    database.init_db(str(tmp_path / "t.db"))
    # 6 cohorts; score picks A (rises), pct picks B (falls).
    entry_dates = ["2026-11-02", "2026-11-03", "2026-11-04",
                   "2026-11-05", "2026-11-06", "2026-11-09"]
    prices = {"sz000001": {}, "sz000002": {}, "sh000001": {}}
    from app.services import trading_calendar
    for date in entry_dates:
        picks_history.save_all(_picks([
            {"code": "000001", "symbol": "sz000001", "name": "甲",
             "price": 10.0, "score": 90, "pct": 1.0},
            {"code": "000002", "symbol": "sz000002", "name": "乙",
             "price": 10.0, "score": 50, "pct": 9.0},
        ]), date=date)
        targets = trading_calendar.trading_days_after(date, 20)
        for i, day in enumerate(targets, 1):
            prices["sz000001"][day] = 10.0 * (1 + 0.01 * i)
            prices["sz000002"][day] = 10.0 * (1 - 0.01 * i)
            prices["sh000001"][day] = 100.0
        prices["sh000001"][date] = 100.0
    result = score_validation.evaluate(
        board="short", top_n=1, cost_bps=15, min_cohorts=5,
        daily_fetcher=_synthetic_daily(prices))
    assert result["status"] == "ok"
    assert result["cohorts_total"] == 6
    h1 = result["horizons"]["1"]
    assert h1["score"]["avg_return_pct"] == 1.0
    assert h1["pct_only"]["avg_return_pct"] == -1.0
    assert h1["score"]["coverage"] == 1.0
    assert h1["score"]["avg_net_return_pct"] == 0.7  # -0.3pp cost
    assert h1["score_minus_pct_net_relative_pp"] == 2.0
    assert result["conclusion"] and "评分" in result["conclusion"]


def test_score_validation_insufficient(tmp_path):
    database.init_db(str(tmp_path / "t.db"))
    picks_history.save_all(_picks([
        {"code": "000001", "symbol": "sz000001", "name": "甲",
         "price": 10.0, "score": 90, "pct": 1.0}]), date="2026-12-03")
    result = score_validation.evaluate(
        board="short",
        daily_fetcher=lambda s, c: (_ for _ in ()).throw(
            RuntimeError("no bars")))
    assert result["status"] == "insufficient_data"
    assert result["conclusion"] is None
    assert result["cohorts_total"] == 1


# ---- 4) collector acceptance metrics ----

def _round(started, ok=True, path="batch", lag=3.0, dur=4000,
           reason="", error=""):
    return {"date": "2026-12-04", "started_at": started,
            "finished_at": started, "ok": ok, "source_path": path,
            "fallback_reason": reason, "received": 5581,
            "expected": 5581, "quote_time": started,
            "collected_at": started, "quote_lag_secs": lag,
            "duration_ms": dur, "trading_phase": "morning",
            "error": error}


def test_acceptance_summary(tmp_path):
    database.init_db(str(tmp_path / "t.db"))
    rows = [
        _round("2026-12-04T09:30:00"),
        _round("2026-12-04T09:30:15", lag=5.0),
        _round("2026-12-04T10:00:00", path="paginated_fallback",
               reason="batch_rejected:missing_batch:5"),
        _round("2026-12-04T11:30:00"),
        _round("2026-12-04T13:00:20", lag=4.0),
        _round("2026-12-04T15:00:30", lag=2.0),
        _round("2026-12-04T14:00:00", ok=False, error="boom"),
    ]
    for r in rows:
        database.save_collector_round(r)
    out = acceptance.summarize("2026-12-04")
    assert out["status"] == "ok" and out["is_trading_day"]
    assert out["expected_rounds"] == 960
    assert out["rounds_attempted"] == 7 and out["rounds_ok"] == 6
    assert out["paginated_fallback_count"] == 1
    assert out["quote_lag_secs"]["max"] == 5.0
    assert out["lunch_resume"]["delay_secs_after_1300"] == 20.0
    assert out["close_last_round"]["started_at"].endswith("15:00:30")
    assert out["morning_last_round"]["started_at"].endswith("11:30:00")
    assert out["errors"] == ["boom"]
    # No recorded rounds -> insufficient, never a pass.
    empty = acceptance.summarize("2026-12-07")
    assert empty["status"] == "insufficient_data"
    assert empty["rounds_attempted"] == 0


def test_acceptance_resilience_and_daily_report(tmp_path):
    database.init_db(str(tmp_path / "t2.db"))
    rows = [
        _round("2026-12-04T09:30:00", ok=False,
               error="CircuitOpenError: sina_market circuit OPEN"),
        _round("2026-12-04T09:30:15", ok=False, error="boom"),
        _round("2026-12-04T09:31:00"),
    ]
    for r in rows:
        database.save_collector_round(r)
    out = acceptance.summarize("2026-12-04")
    assert out["resilience"]["circuit_open_rounds"] == 1
    assert out["resilience"]["longest_failure_streak"] == 2
    assert out["resilience"]["recovery_count"] == 1
    assert out["resilience"]["recoveries"][0]["downtime_secs"] == 60.0
    assert out["verdict"] == "partial_day"
    report = acceptance.persist_daily_report("2026-12-04")
    saved = database.get_acceptance_report("2026-12-04")
    assert saved["content_hash"] == report["content_hash"]
    assert saved["payload"]["sample_progress"]["target_days"] == 20
    assert saved["payload"]["sample_progress"][
        "ready_for_weight_review"] is False
