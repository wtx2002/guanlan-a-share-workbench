import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["GUANLAN_NO_COLLECT"] = "1"
os.environ["GUANLAN_DB"] = os.path.join(
    os.path.dirname(__file__), "test_guanlan.db")

from fastapi.testclient import TestClient

from app import main
from app.services import capital as cap


def _seat(code, net, dept="机构专用", trade_id="t1", buy=None, sell=None):
    return {"SECURITY_CODE": code, "OPERATEDEPT_NAME": dept,
            "OPERATEDEPT_CODE": "10634757", "TRADE_ID": trade_id,
            "NET": net, "BUY": buy if buy is not None else max(net, 0),
            "SELL": sell if sell is not None else max(-net, 0),
            "CHANGE_RATE": 9.9, "CLOSE_PRICE": 10.0}


def test_aggregate_institutions_dedupes_and_filters():
    buy = [_seat("000988", 2e8), _seat("002241", -3e8),
           _seat("600519", 5e8, dept="某证券营业部")]  # non-institution
    sell = [_seat("000988", 2e8),  # duplicate row across reports
            _seat("000988", -0.5e8, trade_id="t2"),
            _seat("002241", -1e8, trade_id="t3")]
    net_buy, net_sell = cap.aggregate_institutions(
        buy, sell, {"000988": "华工科技", "002241": "歌尔股份"})
    assert net_buy[0]["code"] == "000988"
    assert net_buy[0]["net_yi"] == 1.5 and net_buy[0]["seats"] == 2
    assert net_buy[0]["name"] == "华工科技"
    assert net_sell[0]["code"] == "002241"
    assert net_sell[0]["net_yi"] == -4.0
    assert all(r["code"] != "600519" for r in net_buy + net_sell)


def test_parse_block_trades_discount_first():
    rows = [
        {"SECURITY_CODE": "000001", "SECURITY_NAME_ABBR": "甲",
         "PREMIUM_RATIO": -0.02, "DEAL_AMT": 1e8, "DEAL_PRICE": 9.8,
         "CLOSE_PRICE": 10.0, "BUYER_NAME": "机构专用",
         "SELLER_NAME": "某营业部", "CHANGE_RATE": 1.0},
        {"SECURITY_CODE": "000002", "SECURITY_NAME_ABBR": "乙",
         "PREMIUM_RATIO": -0.20, "DEAL_AMT": 5e7, "DEAL_PRICE": 8.0,
         "CLOSE_PRICE": 10.0, "BUYER_NAME": "某营业部",
         "SELLER_NAME": "机构专用", "CHANGE_RATE": -1.0},
        {"SECURITY_CODE": "000003", "PREMIUM_RATIO": None},
    ]
    out = cap.parse_block_trades(rows)
    assert [r["code"] for r in out] == ["000002", "000001"]
    assert out[0]["discount_pct"] == 20.0


def test_parse_block_trades_includes_beijing_920_code():
    out = cap.parse_block_trades([{
        "SECURITY_CODE": "920475", "SECURITY_NAME_ABBR": "三友科技",
        "PREMIUM_RATIO": -0.016216216216, "DEAL_AMT": 5369000,
        "DEAL_PRICE": 9.1, "CLOSE_PRICE": 9.25,
        "BUYER_NAME": "买方营业部", "SELLER_NAME": "卖方营业部",
        "CHANGE_RATE": -4.3433,
    }])
    assert len(out) == 1
    assert out[0]["code"] == "920475"
    assert out[0]["symbol"] == "bj920475"
    assert out[0]["amount"] == 5369000
    assert out[0]["discount_pct"] == 1.62


def test_parse_northbound_discontinued():
    out = cap.parse_northbound({"data": {"s2n": ["x"], "n2s": ["y"]}})
    assert out["status"] == "discontinued"
    assert "2024-08-19" in out["note"]
    assert "s2n" not in out and "n2s" not in out


def _stock(**kw):
    base = {"code": "000001", "name": "测试股", "price": 10.5, "pct": 5.0,
            "amount": 3e8, "high": 10.55, "low": 9.9, "open": 10.0,
            "prev_close": 10.0}
    base.update(kw)
    return base


def test_volume_signals_three_kinds():
    stocks = [
        _stock(code="000001"),  # entry: +5% near high, 3亿
        _stock(code="000002", pct=6.0, price=10.2, high=10.8),  # exit 长上影
        _stock(code="000003", pct=0.5, price=10.05, open=10.0, low=9.7,
               high=10.1),  # dip 探底回升
        _stock(code="000004", name="ST测试"),  # excluded
        _stock(code="000005", amount=5e7),  # too small
    ]
    out = cap.volume_signals(stocks)
    assert [r["code"] for r in out["main_entry"]] == ["000001"]
    assert [r["code"] for r in out["main_exit"]] == ["000002"]
    assert [r["code"] for r in out["dip_buy"]] == ["000003"]


def test_latest_trade_date_steps_back():
    from datetime import date
    calls = []

    def fake_fetch(report, date_str):
        calls.append(date_str)
        return [{"x": 1}] if date_str == "2026-12-02" else []

    date_str, rows = cap._latest_trade_date(
        fetch=fake_fetch, today=date(2026, 12, 3))
    assert date_str == "2026-12-02" and rows
    assert calls == ["2026-12-03", "2026-12-02"]


def test_capital_maps_full_and_connect(monkeypatch):
    buy = [_seat("000988", 2e8), _seat("000988", 1e8, dept="深股通专用",
                                       trade_id="c1")]
    sell = [_seat("002241", -3e8)]
    block_rows = [
        {"SECURITY_CODE": "000988", "SECURITY_NAME_ABBR": "华工科技",
         "PREMIUM_RATIO": -0.03, "DEAL_AMT": 1e8, "DEAL_PRICE": 9.7,
         "CLOSE_PRICE": 10.0, "BUYER_NAME": "机构专用",
         "SELLER_NAME": "某营业部", "CHANGE_RATE": 9.9},
        {"SECURITY_CODE": "000988", "SECURITY_NAME_ABBR": "华工科技",
         "PREMIUM_RATIO": -0.12, "DEAL_AMT": 5e7, "DEAL_PRICE": 8.8,
         "CLOSE_PRICE": 10.0, "BUYER_NAME": "某营业部",
         "SELLER_NAME": "机构专用", "CHANGE_RATE": 9.9},
    ]
    monkeypatch.setattr(cap, "_latest_trade_date",
                        lambda: ("2026-12-02", buy))
    monkeypatch.setattr(
        cap, "fetch_report",
        lambda report, date_str: sell if "SELL" in report else block_rows)
    maps = cap.build_capital_maps(
        [{"code": "000988", "name": "华工科技"}])
    assert maps["institution"]["000988"]["net_yi"] == 2.0
    assert maps["institution"]["002241"]["net_yi"] == -3.0
    assert maps["connect"]["000988"]["net_yi"] == 1.0
    assert maps["block"]["000988"]["discount_pct"] == 12.0  # 取最深折价
    assert maps["errors"] == {}


def test_block_trades_use_own_latest_date_not_billboard_date(monkeypatch):
    block_rows = [{
        "SECURITY_CODE": "920475", "SECURITY_NAME_ABBR": "三友科技",
        "PREMIUM_RATIO": -0.016216216216, "DEAL_AMT": 5369000,
        "DEAL_PRICE": 9.1, "CLOSE_PRICE": 9.25,
        "BUYER_NAME": "买方营业部", "SELLER_NAME": "卖方营业部",
        "CHANGE_RATE": -4.3433,
    }]
    monkeypatch.setattr(cap, "_latest_trade_date",
                        lambda: ("2026-12-04", []))
    monkeypatch.setattr(cap, "_latest_block_trades",
                        lambda: ("2026-12-07", block_rows))
    monkeypatch.setattr(cap, "fetch_report", lambda report, date_str: [])
    monkeypatch.setattr(cap, "fetch_json", lambda url: {})
    monkeypatch.setattr(cap.fund_flow, "get_fund_flow", lambda: {})
    monkeypatch.setattr(cap.fund_flow, "section", lambda data: {
        "fetched": 1, "main_inflow_top": [], "main_outflow_top": []})

    stocks = [{"code": f"{i:06d}", "name": "测试", "price": 10,
               "pct": 0, "amount": 0, "high": 10, "low": 10,
               "open": 10, "prev_close": 10} for i in range(1000)]
    data = cap.build_signals(stocks)
    assert data["trade_date"] == "2026-12-04"
    assert data["block_trade_date"] == "2026-12-07"
    assert data["block_trade_count"] == 1
    assert data["block_trade_amount"] == 5369000
    assert data["block_trade_discounts"][0]["symbol"] == "bj920475"

    maps = cap.build_capital_maps(stocks)
    assert maps["trade_date"] == "2026-12-04"
    assert maps["block_trade_date"] == "2026-12-07"
    assert maps["block"]["920475"]["amount"] == 5369000


def test_capital_api(monkeypatch):
    fake = {"trade_date": "2026-12-02", "institution_net_buy": [],
            "institution_net_sell": [], "block_trade_discounts": [],
            "northbound": cap.parse_northbound(),
            "volume_signals": {"main_entry": [], "dip_buy": [],
                               "main_exit": []},
            "disclaimer": cap.DISCLAIMER}
    monkeypatch.setattr(cap, "get_signals",
                        lambda stocks=None, force=False: fake)
    with TestClient(main.app) as client:
        r = client.get("/api/v1/capital/signals")
    assert r.status_code == 200
    assert r.json()["trade_date"] == "2026-12-02"


def test_latest_report_date_skips_non_trading_days():
    from datetime import date
    calls = []

    def fake_fetch(report, date_str):
        calls.append(date_str)
        return [{"x": 1}] if date_str == "2026-12-04" else []

    # 2026-12-06 is a Sunday: Sat/Sun must not be queried at all.
    date_str, rows = cap._latest_report_date(
        "RPT_DATA_BLOCKTRADE", fetch=fake_fetch,
        today=date(2026, 12, 6))
    assert date_str == "2026-12-04" and rows
    assert calls == ["2026-12-04"]


def test_build_signals_labels_actual_dates_sources_and_missing(
        monkeypatch):
    from datetime import date
    monkeypatch.setattr(cap, "_latest_trade_date",
                        lambda: ("2026-12-04", [_seat("000988", 2e8)]))
    monkeypatch.setattr(cap, "_latest_block_trades",
                        lambda: ("", []))
    monkeypatch.setattr(cap, "fetch_report", lambda report, d: [])
    monkeypatch.setattr(cap.fund_flow, "get_fund_flow", lambda: {})
    monkeypatch.setattr(cap.fund_flow, "section", lambda data: {
        "source": "东方财富资金流向", "fetched": 1000,
        "complete": True, "main_inflow_top": [],
        "main_outflow_top": []})
    stocks = [{"code": f"{i:06d}", "name": "测试", "price": 10,
               "pct": 0, "amount": 0, "high": 10, "low": 10,
               "open": 10, "prev_close": 10} for i in range(1000)]
    # Sunday: billboard is Friday's, block trade missing entirely.
    data = cap.build_signals(stocks, today=date(2026, 12, 6))
    assert data["is_trading_day_today"] is False
    assert any("龙虎榜实际数据日期是2026-12-04" in n
               for n in data["data_notes"])
    assert any("大宗交易没有取到数据" in n
               for n in data["data_notes"])
    assert data["complete"] is False
    assert "大宗交易" in data["missing_parts"]
    assert "东方财富龙虎榜" in data["sources"]["billboard"]
    assert data["cached"] is False


def test_get_signals_cache_hit_is_labelled_without_refetch(monkeypatch):
    import time
    cached = {"trade_date": "2026-12-04", "data_notes": [],
              "institution_net_buy": [],
              "volume_signals": {"main_entry": []},
              "fund_flow": {"fetched": 1}}
    monkeypatch.setitem(cap._cache, "data", cached)
    monkeypatch.setitem(cap._cache, "ts", time.time())
    monkeypatch.setattr(
        cap, "build_signals",
        lambda stocks=None: (_ for _ in ()).throw(
            AssertionError("cache hit must not refetch")))
    out = cap.get_signals([])
    assert out["cached"] is True
    assert any("缓存" in n for n in out["data_notes"])


def test_fetch_report_refuses_silent_pagination_truncation(monkeypatch):
    import pytest
    monkeypatch.setattr(cap, "fetch_json", lambda url: {
        "result": {"data": [{"x": 1}], "pages": 11}})
    with pytest.raises(RuntimeError, match="分页太多"):
        cap.fetch_report("RPT_DATA_BLOCKTRADE", "2026-12-04")
