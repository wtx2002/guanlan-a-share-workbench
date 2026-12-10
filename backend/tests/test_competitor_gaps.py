"""Competitor-gap batch 1 (4 items) + batch 2 (A-H) tests."""
import os
import sys
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["GUANLAN_NO_COLLECT"] = "1"

from fastapi.testclient import TestClient

from app import database, main
from app.services import ai_analysis as ai
from app.services import (
    anomaly_reasons,
    backtest,
    calibration,
    discipline,
    event_calendar,
    limit_review,
    screener,
    valuation,
)

TZ = ZoneInfo("Asia/Shanghai")


def _stock(code="000001", **kw):
    base = {"symbol": "sz" + code, "code": code, "name": "测试股",
            "price": 11.0, "pct": 10.0, "amount": 2e9, "high": 11.0,
            "low": 10.2, "open": 10.5, "prev_close": 10.0,
            "turnover": 8.0, "per": 10.0, "pb": 1.2,
            "mktcap": 5e7, "nmc": 4e7}
    base.update(kw)
    return base


# ---- 1 涨停复盘 ----
def test_limit_review_cohort_and_ladder():
    today = date(2026, 12, 7)  # Monday
    history = [
        {"date": "2026-12-03", "limit_up_codes": ["000001"]},
        {"date": "2026-12-04", "limit_up_codes": ["000001", "000002"]},
    ]
    stocks = {
        "000001": _stock("000001"),  # again limit-up today
        "000002": _stock("000002", price=9.5, pct=-5.0, high=10.4,
                         open=10.2),
    }
    out = limit_review.build_review(stocks, history, today=today)
    assert out["status"] == "ok" and out["sample_date"] == "2026-12-04"
    assert out["sample_is_prev_trading_day"] is True
    me = out["money_effect"]
    assert me["promoted"] == 1 and me["promotion_rate_pct"] == 50.0
    assert me["red_rate_pct"] == 50.0
    ladder = {row["height"]: row for row in out["ladder"]}
    assert ladder[3]["stocks"][0]["code"] == "000001"
    assert "不代表涨停排队真实成交" in out["basis"]["board_trade_return"]


def test_limit_review_insufficient_and_gap():
    out = limit_review.build_review({}, [], today=date(2026, 12, 7))
    assert out["status"] == "insufficient_data"
    history = [{"date": "2026-12-01", "limit_up_codes": ["000001"]}]
    out = limit_review.build_review(
        {"000001": _stock()}, history, today=date(2026, 12, 7))
    assert out["sample_is_prev_trading_day"] is False
    assert "不是上一交易日" in out["sample_gap_note"]


def test_limit_review_non_trading_day_labels_actual_date_and_missing():
    # 2026-12-05 is a Saturday; snapshot is Friday's close.
    history = [{"date": "2026-12-03",
                "limit_up_codes": ["000001", "000002"]}]
    out = limit_review.build_review(
        {"000001": _stock()}, history, today=date(2026, 12, 5),
        snapshot_at="2026-12-04T15:00:00+08:00")
    assert out["is_trading_day_today"] is False
    assert out["actual_data_date"] == "2026-12-04"
    assert any("不是交易日" in n for n in out["data_notes"])
    assert any("实际数据日期是2026-12-04" in n
               for n in out["data_notes"])
    assert out["missing_count"] == 1
    assert out["missing_codes"] == ["000002"]
    assert out["complete"] is False
    assert any("结果不完整" in n and "000002" in n
               for n in out["data_notes"])
    assert "本地落库" in out["source_note"]
    empty = limit_review.build_review({}, [], today=date(2026, 12, 7))
    assert empty["sample_date"] is None
    assert empty["sample_count"] is None
    assert any("空缺" in n for n in empty["data_notes"])


# ---- 2 异动原因卡 ----
def _anomaly(ts):
    return {"kind": "surge", "code": "000001", "symbol": "sz000001",
            "name": "测试股", "price": 10.5, "pct": 5.0,
            "move_pct": 3.2, "amount_inc": 2e8, "amount": 1e9,
            "ts": ts}


def _news(text, credibility, when, code="000001"):
    return {"source": "announcement", "credibility": credibility,
            "time": when, "first_seen_at": when, "text": text,
            "score": 8, "url": "https://example.com",
            "stocks": [{"symbol": code, "name": "测试股"}]}


def test_reason_cards_rumor_clarification_policy_none():
    anchor = datetime(2026, 12, 7, 10, 0, tzinfo=TZ)
    ts = int(anchor.timestamp())
    rumor = _news("传闻测试股获大单", "rumor_unverified",
                  "2026-12-07 09:00:00")
    out = anomaly_reasons.build_cards([_anomaly(ts)], [rumor])
    assert out["cards"][0]["conclusion"] == "仅传闻未证实"
    clarify = _news("测试股澄清公告：不存在重大事项", "official",
                    "2026-12-07 09:30:00")
    out = anomaly_reasons.build_cards([_anomaly(ts)], [rumor, clarify])
    assert out["cards"][0]["conclusion"] == "存在澄清否认"
    policy = _news("政策支持测试行业发展", "policy",
                   "2026-12-07 08:00:00", code="")
    policy["stocks"] = []
    policy["text"] = "政策支持半导体行业发展"
    out = anomaly_reasons.build_cards(
        [_anomaly(ts)], [policy],
        board_map={"000001": {"board_name": "半导体"}})
    assert out["cards"][0]["conclusion"] == "仅政策上下文"
    out = anomaly_reasons.build_cards([_anomaly(ts)], [])
    card = out["cards"][0]
    assert card["conclusion"] == "无明确催化"
    assert "板块归属无数据" in card["sector_note"]


# ---- 3 一句话选股 ----
def test_screener_parse_and_unparsed():
    parsed = screener.parse_query(
        "找市值大于500亿、PE小于20、ROE不低于15%、涨幅介于2%和5%的"
        "半导体板块股票，排除ST，顺便看看天气")
    fields = {c["field"]: c for c in parsed["conditions"]}
    assert fields["mktcap"]["value"] == 500e8
    assert fields["per"]["op"] == "<" and fields["per"]["value"] == 20
    assert fields["roe_pct"]["op"] == ">="
    assert fields["pct"]["op"] == "between"
    assert fields["sector"]["value"] == "半导体"
    assert "exclude_st" in fields
    assert any("天气" in frag for frag in parsed["unparsed"])


def test_screener_run_financial_missing_counted():
    stocks = [_stock("000001"), _stock("000002", name="ST坏股")]
    conditions = [
        {"field": "mktcap", "op": ">", "value": 100e8},
        {"field": "roe_pct", "op": ">=", "value": 10,
         "source": "financial"},
        {"field": "exclude_st", "op": "=", "value": True},
    ]
    out = screener.run_screen(
        stocks, conditions,
        financial={"000001": {"roe_pct": 18.0,
                              "report_name": "2026三季报"}})
    assert out["matched_count"] == 1
    assert out["results"][0]["values"]["roe_pct"] == 18.0
    out2 = screener.run_screen(stocks, conditions, financial={})
    assert out2["matched_count"] == 0
    assert out2["missing_financial_excluded"] >= 1


# ---- 4 事件日历（单源失败隔离）----
def test_event_calendar_source_isolation(monkeypatch):
    def fake_fetch_all(report, filt="", **kw):
        if report == "RPT_LIFT_STAGE":
            return ([{"SECURITY_CODE": "000001",
                      "SECURITY_NAME_ABBR": "测试股",
                      "FREE_DATE": "2026-12-10 00:00:00",
                      "LIFT_MARKET_CAP": 600000, "FREE_RATIO": 0.12,
                      "CURRENT_FREE_SHARES": 10000,
                      "FREE_SHARES_TYPE": "首发原股东"}], 1)
        raise RuntimeError("down")
    monkeypatch.setattr(event_calendar.datacenter, "fetch_all",
                        fake_fetch_all)
    monkeypatch.setattr(
        event_calendar.datacenter, "fetch_report",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
    event_calendar._cache.clear()
    out = event_calendar.fetch_calendar(
        days=30, codes=["000001"], today=date(2026, 12, 7))
    assert out["categories"]["unlock"]["status"] == "ok"
    assert out["categories"]["earnings"]["status"] == "source_down"
    assert out["events"][0]["risk"] == "高"
    event_calendar._cache.clear()


# ---- A 校准分桶 ----
def test_calibration_volume_category_and_tertiles():
    item = {"breakdown": {"volume": {
        "score": 5, "missing": False,
        "evidence": [{"kind": "main_entry", "signal": "主力进场"}]}}}
    assert calibration.volume_category(item) == "entry"
    item["breakdown"]["volume"]["evidence"] = [
        {"kind": "main_exit", "signal": "主力撤离"}]
    assert calibration.volume_category(item) == "exit"
    thresholds = calibration._tertile_thresholds(list(range(1, 100)))
    assert calibration._bucket(1, thresholds) == "low"
    assert calibration._bucket(99, thresholds) == "high"
    assert calibration._bucket(50, thresholds) == "mid"


# ---- B 除权闭环 ----
def _bars(n=80, split_at=None, dividend_at=None):
    bars, price = [], 10.0
    day = date(2026, 1, 5)
    for i in range(n):
        while day.weekday() >= 5:
            day += timedelta(days=1)
        raw = price
        factor = 1.0
        if split_at is not None and i >= split_at:
            raw, factor = price / 2, 2.0
        if dividend_at is not None and i >= dividend_at:
            raw, factor = price - 0.5, price / (price - 0.5)
        bars.append({"date": day.isoformat(), "open": raw,
                     "close": raw * factor, "high": raw * factor,
                     "low": raw * factor, "volume": 1e6,
                     "raw_open": raw, "raw_close": raw,
                     "raw_high": raw, "raw_low": raw})
        day += timedelta(days=1)
        price *= 0.98 if i == 30 else 1.03 if i == 31 else 1.01 if i > 31 else 1.0
    return bars


def test_backtest_mark_price_qfq_only():
    bar = {"close": 5.0}  # qfq only after 10转10
    assert backtest.mark_price(bar, entry_factor=0.5) == 10.0
    bar2 = {"close": 5.0, "raw_close": 5.0}
    assert backtest.mark_price(bar2, entry_factor=0.5) == 10.0


def test_backtest_split_no_fake_crash():
    bars = _bars(split_at=40)
    out = backtest.run_backtest(bars, "ma_breakout", symbol="sz000001")
    assert out["max_drawdown_pct"] > -20
    assert "未扣分红税" in out["data_limitations"]


# ---- F/G 成本/组合/择时 ----
def test_backtest_asymmetric_costs_and_timing():
    bars = _bars()
    model = dict(backtest.DEFAULT_COST_MODEL)
    out = backtest.run_backtest(bars, "ma_breakout", symbol="sz000001",
                                cost_model=model, slippage=0.001)
    if out["trade_list"]:
        trade = out["trade_list"][0]
        assert trade["stamp_tax"] > 0
        assert trade["commission"] >= 5.0
        assert trade["return_pct"] < trade["gross_return_pct"]
    blocked = backtest.run_backtest(
        bars, "ma_breakout", symbol="sz000001",
        timing={"mode": "sentiment", "threshold": 50, "series": {}})
    assert blocked["trades"] == 0
    assert blocked["timing_blocked_count"] >= 1


def test_portfolio_backtest_limits():
    bars = {"sz000001": _bars(), "sz000002": _bars()}
    out = backtest.run_portfolio(
        bars, "ma_breakout", max_positions=1, max_position_pct=0.4,
        cost_model=dict(backtest.DEFAULT_COST_MODEL))
    assert out["avg_cash_ratio_pct"] >= 50
    assert out["params"]["max_positions"] == 1
    assert "equity_curve" in out


# ---- C/D 长线排雷/短线共振/情绪过滤 ----
def test_long_risk_screen_red_yellow_missing():
    stock = _stock()
    red = ai.long_risk_screen(stock, {"deducted_profit": -1e8,
                                      "ocf": 1e8,
                                      "goodwill_ratio_pct": 10})
    assert red["verdict"] == "exclude"
    missing = ai.long_risk_screen(stock, None)
    assert missing["verdict"] == "downgrade" and missing["penalty"] == 8
    ok = ai.long_risk_screen(stock, {"deducted_profit": 1e8,
                                     "ocf": 1.2e8,
                                     "goodwill_ratio_pct": 5,
                                     "debt_ratio_pct": 40})
    assert ok["verdict"] == "pass"


def test_build_picks_resonance_and_sentiment_gate():
    stocks = [_stock("000001"), _stock("000002"),
              _stock("000003", pct=6.0, price=10.6, high=10.6)]
    sectors = {"gn_x": {"kind": "concept", "name": "测试概念",
                        "pct": 5.0, "leader": "测试股",
                        "leader_pct": 10.0}}
    members = {c: ["gn_x"] for c in ("000001", "000002", "000003")}
    data = ai.build_picks(stocks, sectors, sector_members=members)
    top = data["short"][0]
    assert top["breakdown"]["resonance"]["score"] == 4.0
    cold = ai.build_picks(stocks, sectors, sector_members=members,
                          sentiment_temperature=10,
                          sentiment_date="2026-12-07")
    assert cold["sentiment_gate"]["threshold"] == 45
    no_temp = ai.build_picks(stocks, sectors)
    assert no_temp["sentiment_gate"]["temperature"] is None
    assert "无数据" in no_temp["sentiment_gate"]["note"]


def test_build_picks_long_excluded_listed():
    stocks = [_stock("000001", pct=1.0, turnover=1.0)]
    data = ai.build_picks(
        stocks, {},
        financial_summaries={"000001": {
            "deducted_profit": -1e8, "ocf": 1e8,
            "goodwill_ratio_pct": 5, "report_name": "2026三季报"}})
    assert data["long"] == []
    assert data["long_excluded"][0]["code"] == "000001"


# ---- E 估值坐标 ----
def test_valuation_percentile_and_industry():
    bars = [{"date": (date(2023, 1, 2) + timedelta(days=i)).isoformat(),
             "raw_close": 10.0 + i * 0.01, "close": 10.0 + i * 0.01}
            for i in range(300)]
    fin = [{"REPORT_DATE": "2022-12-31", "NOTICE_DATE": "2023-03-01",
            "EPSJB": 1.0, "BPS": 5.0}]
    out = valuation.percentile_series(bars, fin)
    assert out["pb"]["status"] == "ok"
    assert out["pb"]["samples"] >= 60
    assert out["pe"]["current"] > 10
    stocks = {f"00000{i}": _stock(f"00000{i}", per=10 + i, pb=1 + i / 10)
              for i in range(1, 8)}
    board_map = {c: {"board_name": "银行"} for c in stocks}
    med = valuation.industry_median("000001", stocks, board_map)
    assert med["status"] == "ok" and med["pe"]["median"] == 14
    assert valuation.industry_median("999999", stocks, {})["status"] \
        == "no_data"


# ---- H 纪律闭环 ----
def test_discipline_plan_close_attribution(tmp_path):
    database.init_db(str(tmp_path / "t.db"))
    pos = discipline.create({
        "code": "000001", "name": "测试股", "shares": 1000,
        "cost": 10.0, "stop_loss": 9.2, "industry": "银行",
        "take_profit_pct": 20, "trailing_activate_pct": 15,
        "trailing_drawdown_pct": 8, "plan_reason": "低估值",
        "plan_source": "长线榜", "plan_score": 72})
    stocks = {"000001": _stock(price=12.5, pct=25.0)}
    out = discipline.evaluate(stocks=stocks, assets=100000,
                              sentiment_temperature=10)
    kinds = {a["kind"] for a in out["alerts"]}
    assert "take_profit" in kinds
    assert out["sentiment_cap"]["cap_pct"] == 30.0
    assert out["industry_concentration"][0]["industry"] == "银行"
    closed = discipline.close(pos["id"], {"close_price": 12.0,
                                          "close_reason": "止盈",
                                          "closed_at": "2026-12-07"})
    assert closed["status"] == "closed"
    assert closed["realized_pct"] == 20.0
    attr = calibration.discipline_attribution()
    assert attr["closed_count"] == 1
    assert attr["by_close_reason"][0]["group"] == "止盈"
    assert attr["by_close_reason"][0]["status"] == "insufficient_data"


def test_discipline_trailing_lock(tmp_path):
    database.init_db(str(tmp_path / "t.db"))
    pos = discipline.create({
        "code": "000001", "shares": 100, "cost": 10.0,
        "trailing_activate_pct": 10, "trailing_drawdown_pct": 5})
    database.set_position_peak(pos["id"], 12.0)
    out = discipline.evaluate(
        stocks={"000001": _stock(price=11.3)}, assets=100000)
    assert any(a["kind"] == "trailing_lock" for a in out["alerts"])


# ---- API ----
def test_gaps_api(monkeypatch, tmp_path):
    # TestClient 启动走 lifespan，会按 config.DB_PATH 初始化；
    # 必须让真正启动的应用也用 tmp_path，否则重复运行会读到
    # 固定测试库里的旧自选，结果不稳定。
    monkeypatch.setattr(main.config, "DB_PATH", str(tmp_path / "t.db"))
    database.init_db(str(tmp_path / "t.db"))
    monkeypatch.setattr(main.state, "stocks", {"000001": _stock()})
    monkeypatch.setattr(main.state, "sectors", {})
    with TestClient(main.app) as client:
        r = client.get("/api/v1/market/limit-review")
        assert r.status_code == 200
        assert r.json()["status"] == "insufficient_data"
        r = client.post("/api/v1/screener/parse",
                        json={"text": "PE小于20的股票"})
        assert r.json()["conditions"][0]["field"] == "per"
        r = client.get("/api/v1/events/calendar?scope=watchlist")
        assert r.status_code == 200 and r.json()["events"] == []
        r = client.get("/api/v1/anomalies/reason-cards")
        assert r.status_code == 200


def test_timing_pass_threshold_zero_and_pass_reason_none():
    # Regression: threshold=0 must not be swallowed into default
    # 50, and an allowed entry must report reason=None (both
    # index_ma20 and sentiment), not a "below" reason.
    day = "2026-12-07"
    assert backtest._timing_pass(
        {"mode": "sentiment", "threshold": 0,
         "series": {day: 10}}, day) == (True, None)
    assert backtest._timing_pass(
        {"mode": "sentiment", "threshold": 50,
         "series": {day: 60}}, day) == (True, None)
    assert backtest._timing_pass(
        {"mode": "sentiment", "threshold": 50,
         "series": {day: 40}}, day) == (
            False, "sentiment_below_threshold")
    # Missing threshold still defaults to 50.
    assert backtest._timing_pass(
        {"mode": "sentiment", "series": {day: 40}}, day) == (
            False, "sentiment_below_threshold")
    assert backtest._timing_pass(
        {"mode": "index_ma20",
         "series": {day: {"close": 11, "ma20": 10}}}, day) == (
            True, None)
    assert backtest._timing_pass(
        {"mode": "index_ma20",
         "series": {day: {"close": 9, "ma20": 10}}}, day) == (
            False, "index_below_ma20")
    assert backtest._timing_pass(
        {"mode": "index_ma20", "series": {day: True}}, day) == (
            True, None)
    assert backtest._timing_pass(
        {"mode": "index_ma20", "series": {day: False}}, day) == (
            False, "index_below_ma20")
