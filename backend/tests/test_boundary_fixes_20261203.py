"""Five boundary regressions from the 13d5dd5 review (synthetic).

1. Historical board: later-disclosed institution/sector/financial
   data must not score in an earlier replay.
2. Board performance: qfq-only horizon price vs raw entry price is
   insufficient_data, never -50%.
3. Same-time volume baseline wired into the default picks entry;
   ratio 0.5 scores 0, no baseline scores 0 and is labelled.
4. News dedupe is copy-order independent (filter by as_of first).
5. Financial check tolerates a missing field.
No network: fusion sources and daily bars are injected.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["GUANLAN_NO_COLLECT"] = "1"

from app import database
from app.services import ai_analysis as ai
from app.services import financial as fin
from app.services import picks_history


def _stock(**kw):
    base = {"symbol": "sz000001", "code": "000001", "name": "测试股",
            "price": 10.5, "pct": 5.0, "amount": 3e8, "high": 10.55,
            "low": 9.9, "open": 10.0, "prev_close": 10.0,
            "turnover": 8.0, "per": 10.0, "pb": 1.2, "mktcap": 5e7,
            "nmc": 4e7, "quote_time": "2026-12-01 15:00:00"}
    base.update(kw)
    return base


# ---- 1) historical institution / sector / financial gates ----

def test_historical_board_excludes_later_institution():
    maps = {"trade_date": "2026-12-03",  # disclosed after 12-01
            "institution": {"000001": {"net_yi": 5.0, "seats": 3}},
            "connect": {}, "block": {}, "errors": {}}
    data = ai.build_picks([_stock()], {}, capital_maps=maps,
                          as_of="2026-12-01 15:00:00")
    top = data["short"][0]
    assert top["breakdown"]["institution"]["score"] == 0.0  # not +10
    assert top["breakdown"]["institution"]["missing"] is True
    assert data["as_of_gates"]["institution"]["ok"] is False
    # Same record scores once actually disclosed (12-03 evening).
    later = ai.build_picks(
        [_stock(quote_time="2026-12-03 19:00:00")], {},
        capital_maps=maps, as_of="2026-12-03 19:00:00")
    assert later["short"][0]["breakdown"]["institution"][
        "score"] == 10.0
    # No verifiable trade_date exits historical scoring too.
    undated = ai.build_picks(
        [_stock()], {},
        capital_maps={"institution": {"000001": {"net_yi": 5.0}},
                      "connect": {}, "block": {}, "errors": {}},
        as_of="2026-12-01 15:00:00")
    assert undated["short"][0]["breakdown"]["institution"][
        "score"] == 0.0


def test_historical_board_excludes_unverified_sectors_and_financial():
    sectors = {"new_x": {"kind": "industry", "name": "电子",
                         "pct": 9.0, "leader": "测试股",
                         "leader_pct": 5.0}}  # no timestamp
    stock = _stock(financial_evidence={
        "status": "ok", "detail": "已核查",
        "notice_date": "2026-12-03"})
    data = ai.build_picks([stock], sectors,
                          as_of="2026-12-01 15:00:00")
    assert data["sector_strength"]["industry"] == []
    assert data["as_of_gates"]["sector"]["ok"] is False
    long_pick = data["long"][0]
    assert long_pick["financial_evidence"]["status"] == "missing"


# ---- 2) board performance price basis ----

def _save_board(date, items):
    picks_history.save_all(
        {"short": items, "long": [], "scoring_version": "v1",
         "snapshot_id": f"s-{date}", "as_of": f"{date} 15:00:00"},
        date=date)


def test_board_performance_qfq_only_not_minus_50(tmp_path):
    database.init_db(str(tmp_path / "t.db"))
    _save_board("2026-12-01", [{"code": "000001",
                                "symbol": "sz000001", "name": "测试股",
                                "score": 70, "price": 20.0}])

    def qfq_only(symbol, count):
        if symbol == "sh000001":
            bars = [{"date": "2026-12-01", "close": 100.0},
                    {"date": "2026-12-02", "close": 101.0}]
        else:  # entry raw 20, later price only qfq 10
            bars = [{"date": "2026-12-02", "close": 10.0,
                     "adjusted": True}]
        return symbol, bars, "tencent_qfq_only"

    result = picks_history.board_performance(
        "short", "2026-12-01", daily_fetcher=qfq_only)
    day1 = result["items"][0]["horizons"]["1"]
    assert day1["status"] == "insufficient_data"
    assert day1["return_pct"] is None  # never -50%
    assert day1["price_basis"] == "qfq_adjusted_only"
    assert "price_basis_mismatch" in day1["reason"]

    def qfq_pair(symbol, count):
        if symbol == "sh000001":
            bars = [{"date": "2026-12-01", "close": 100.0},
                    {"date": "2026-12-02", "close": 101.0}]
        else:  # qfq entry 10 -> qfq 11 = +10% on one basis
            bars = [{"date": "2026-12-01", "close": 10.0,
                     "adjusted": True},
                    {"date": "2026-12-02", "close": 11.0,
                     "adjusted": True}]
        return symbol, bars, "tencent_qfq_only"

    result = picks_history.board_performance(
        "short", "2026-12-01", daily_fetcher=qfq_pair)
    day1 = result["items"][0]["horizons"]["1"]
    assert day1["status"] == "ok"
    assert day1["price_basis"] == "qfq_adjusted"
    assert day1["entry_price"] == 10.0
    assert day1["return_pct"] == 10.0


# ---- 3) baseline in the default entry ----

def test_default_entry_loads_same_time_baseline(tmp_path, monkeypatch):
    database.init_db(str(tmp_path / "t.db"))
    # Prior-day same-time snapshot: amount 6亿 vs today's 3亿 = 0.5x.
    database.save_market_snapshot(
        "base-1202", "2026-12-02 15:00:00",
        [_stock(amount=6e8, quote_time="2026-12-02 15:00:00")],
        sectors={}, snapshot={"ok": True, "snapshot_id": "base-1202"},
        collected_at="2026-12-02 15:00:00")
    monkeypatch.setattr(ai.news_src, "fetch_all_news",
                        lambda min_score=0: ([], {}))
    monkeypatch.setattr(
        ai.cap, "get_capital_maps",
        lambda stocks=None: {"trade_date": "2026-12-02",
                             "institution": {}, "connect": {},
                             "block": {}, "errors": {}})
    bundle = {"stocks": [_stock(
                  quote_time="2026-12-03 15:00:00")],
              "sectors": {"new_x": {"kind": "industry", "name": "电子",
                                    "pct": 2.0, "leader": "测试股",
                                    "leader_pct": 5.0}},
              "snapshot": {"ok": True, "snapshot_id": "cur-1203",
                           "quote_time": "2026-12-03 15:00:00"}}
    # No baseline argument: the default entry loads it itself.
    data = ai.fetch_picks(as_of="2026-12-03 15:00:00",
                          collector_snapshot=bundle)
    volume = data["short"][0]["breakdown"]["volume"]
    assert volume["score"] == 0.0
    assert volume["evidence"][0]["volume_ratio"] == 0.5
    assert data["source_status"]["volume"]["baseline_loaded"] is True
    assert data["source_status"]["volume"]["baseline"]["dates"] == \
        ["2026-12-02"]


def test_no_baseline_entry_scores_zero_labelled():
    data = ai.build_picks([_stock()], {})
    volume = data["short"][0]["breakdown"]["volume"]
    assert volume["score"] == 0.0
    assert volume["missing"] is True
    assert "无历史同时间成交额基线" in \
        volume["evidence"][0]["reason"]


# ---- 4) news dedupe order independence ----

def test_news_copy_order_does_not_change_score():
    visible = {"source": "sina", "credibility": "official",
               "time": "2026-12-03 14:30:00",
               "first_seen_at": "2026-12-03 14:35:00",
               "text": "测试股拟回购股份并注销", "score": 8,
               "stocks": [{"symbol": "sz000001", "name": "测试股"}]}
    late_copy = {**visible, "source": "wallstreetcn",
                 "first_seen_at": "2026-12-03 15:30:00"}
    for items in ([visible, late_copy], [late_copy, visible]):
        out = ai.news_scores(items, [_stock()],
                             as_of="2026-12-03 15:00:00")
        assert out["000001"]["score"] == 4.0


# ---- 5) financial missing field tolerance ----

def test_financial_missing_parent_yoy_does_not_break_checks():
    main = [{"REPORT_DATE": "2026-09-30",
             "REPORT_DATE_NAME": "2026三季报",
             "TOTALOPERATEREVE": 1e9, "TOTALOPERATEREVETZ": 10.0,
             "PARENTNETPROFIT": 1e8, "PARENTNETPROFITTZ": None,
             "KCFJCXSYJLR": 9e7, "KCFJCXSYJLRTZ": 25.0,
             "ROEJQ": 8.0, "XSMLL": 30.0, "XSJLL": 10.0,
             "ZCFZL": 40.0}]
    checks = {c["name"]: c for c in fin.build_checks(main, [], [])}
    assert checks["扣非净利润"]["label"] == "健康"
    assert "同比无数据" in checks["扣非净利润"]["detail"]
    assert checks["营收增长"]["label"] == "关注"
    assert len(checks) >= 8  # rest of the list still produced
