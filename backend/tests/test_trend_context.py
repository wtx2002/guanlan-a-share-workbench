"""走势对照 acceptance: same +4% day, different structure.

Sample A: consecutive declines then a +4% rebound inside the range.
Sample B: +4% volume breakout above the prior 20-day range.
The card/report must judge them differently and name the segment.
Replay cuts daily/intraday data at the research moment.
"""
import os
import sys
from datetime import date, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["GUANLAN_NO_COLLECT"] = "1"

from app.services import analysis_card as card_svc
from app.services import llm_report
from app.services import trend as trend_svc

MOMENT = "2026-12-03 15:00:00"


def _bars(closes, end=date(2026, 12, 2)):
    days, cur = [], end
    while len(days) < len(closes):
        if cur.weekday() < 5:
            days.append(cur)
        cur -= timedelta(days=1)
    days.reverse()
    return [{"date": d.isoformat(), "open": c, "close": c,
             "high": round(c * 1.01, 4), "low": round(c * 0.99, 4),
             "raw_open": c, "raw_close": c,
             "raw_high": round(c * 1.01, 4),
             "raw_low": round(c * 0.99, 4),
             "volume": 1000, "adjusted": True}
            for d, c in zip(days, closes)]


def _quote(price, pct=4.0, amount=3e8):
    prev = round(price / 1.04, 4)
    return {"symbol": "sz000001", "code": "000001", "name": "测试股",
            "price": price, "pct": pct, "amount": amount,
            "high": price, "low": prev, "open": prev,
            "prev_close": prev, "quote_time": MOMENT}


def _rebound():
    # 25 sessions sliding 14 -> 10, last closes falling into today.
    closes = [round(14 - i * 0.16, 2) for i in range(25)]
    price = round(closes[-1] * 1.04, 2)
    return _quote(price), _bars(closes)


def _breakout():
    # 25 sessions boxed around 10 (range high ~10.1), today +4%.
    closes = [10.0 + (0.05 if i % 2 else -0.05) for i in range(25)]
    closes[-1] = 10.0
    return _quote(10.4), _bars(closes)


def test_same_plus4_rebound_vs_breakout_different_judgment():
    q_a, bars_a = _rebound()
    ctx_a = trend_svc.compute_trend_context(
        q_a, daily_bars=bars_a, baseline_amount=3e8, moment=MOMENT,
        sector={"name": "电子", "pct": 1.0},
        index_quote={"name": "上证指数", "pct": 0.5, "price": 3600})
    q_b, bars_b = _breakout()
    ctx_b = trend_svc.compute_trend_context(
        q_b, daily_bars=bars_b, baseline_amount=1.5e8, moment=MOMENT,
        sector={"name": "电子", "pct": 1.0},
        index_quote={"name": "上证指数", "pct": 0.5, "price": 3600})
    assert q_a["pct"] == q_b["pct"] == 4.0
    assert ctx_a["kind"] == "rebound_after_decline"
    assert ctx_b["kind"] == "volume_breakout"
    assert ctx_a["judgment"] != ctx_b["judgment"]
    assert ctx_a["return_20d_pct"] < 0 < ctx_b["return_20d_pct"] or \
        ctx_b["breakout_20d"] is True
    assert ctx_b["volume_ratio"] == 2.0
    assert ctx_a["relative_sector_pp"] == 3.0
    assert ctx_a["relative_index_pp"] == 3.5
    # Segment named: prior 20 completed sessions with dates.
    for ctx in (ctx_a, ctx_b):
        assert ctx["segment"]["sessions"] == 20
        assert ctx["segment"]["from"] in ctx["text"]
        assert ctx["segment"]["to"] == "2026-12-02"
    card_a = card_svc.build_card(q_a, trend=ctx_a)
    card_b = card_svc.build_card(q_b, trend=ctx_b)
    assert card_a["score"] < card_b["score"]
    assert "连续下跌后反弹" in card_a["plain_summary"]
    assert "放量突破近20日区间" in card_b["plain_summary"]
    report_a = card_svc.build_report(card_a)
    report_b = card_svc.build_report(card_b)
    assert "连续下跌后反弹" in report_a["sections"][0]["body"]
    assert "放量突破近20日区间" in report_b["sections"][0]["body"]


def test_replay_cuts_daily_and_intraday_at_moment():
    q, bars = _breakout()
    future = bars + [
        {"date": "2026-12-03", "open": 99, "close": 99, "high": 99,
         "low": 99, "volume": 1, "adjusted": True},
        {"date": "2026-12-04", "open": 199, "close": 199,
         "high": 199, "low": 199, "volume": 1, "adjusted": True}]
    intraday = [{"time": "2026-12-03 10:00:00", "price": 10.2,
                 "amount": 1e8},
                {"time": "2026-12-03 14:00:00", "price": 99.0,
                 "amount": 9e8}]
    ctx = trend_svc.compute_trend_context(
        q, daily_bars=future, intraday_points=intraday,
        baseline_amount=1.5e8, moment="2026-12-03 11:00:00")
    # Same-date final bar and post-cutoff intraday point excluded.
    assert ctx["range_high_20d"] < 11
    assert ctx["intraday"]["count"] == 1
    assert ctx["intraday"]["last_price"] == 10.2
    assert ctx["segment"]["to"] == "2026-12-02"


def test_missing_trend_data_labelled_not_fabricated():
    ctx = trend_svc.compute_trend_context(
        _quote(10.4), daily_bars=[], moment=MOMENT)
    assert ctx["status"] == "missing"
    assert ctx["return_5d_pct"] is None
    assert ctx["return_20d_pct"] is None
    assert ctx["volume_ratio"] is None
    assert ctx["missing"]
    assert "无数据" in ctx["text"]


def test_trend_facts_pass_citation_validation():
    q, bars = _breakout()
    ctx = trend_svc.compute_trend_context(
        q, daily_bars=bars, baseline_amount=1.5e8, moment=MOMENT,
        sector={"name": "电子", "pct": 1.0},
        index_quote={"name": "上证指数", "pct": 0.5, "price": 3600})
    card = card_svc.build_card(q, trend=ctx)
    trend_ev = next(e for e in card["evidence"]
                    if e["kind"] == "trend")
    ret20 = ctx["return_20d_pct"]
    direction = "上涨" if ret20 > 0 else "下跌"
    content = (
        f"走势判断：放量突破近20日区间，近20日涨跌{direction}"
        f"{abs(ret20):.2f}%，同时间量比2.00倍。[{trend_ev['id']}]\n"
        "风控提醒：逻辑证伪就走。")
    ok, reason = llm_report.validate_llm_content(content, card)
    assert ok, reason
    # Wrong direction on the same fact must fail.
    bad = content.replace(direction,
                          "下跌" if direction == "上涨" else "上涨")
    ok, _reason = llm_report.validate_llm_content(bad, card)
    assert not ok


def test_raw_price_not_compared_to_qfq_history():
    # Current raw 20, historical raw 20, qfq history 10: the old
    # code reported +100% over 20d and a volume breakout.
    bars = _bars([10.0] * 25)
    for b in bars:
        b.update(raw_open=20.0, raw_close=20.0, raw_high=20.2,
                 raw_low=19.8)
    ctx = trend_svc.compute_trend_context(
        _quote(20.0, pct=0.0), daily_bars=bars,
        baseline_amount=1.5e8, moment=MOMENT)
    assert ctx["price_basis"] == "qfq_adjusted"
    assert ctx["comparable_price"] == 10.0
    assert ctx["return_20d_pct"] == 0.0
    assert ctx["breakout_20d"] is False
    assert ctx["kind"] != "volume_breakout"
    # Adjusted-only history (no raw leg) cannot be converted:
    # labelled insufficient, never mixed with the raw price.
    for b in bars:
        for k in ("raw_open", "raw_close", "raw_high", "raw_low"):
            b.pop(k)
    ctx2 = trend_svc.compute_trend_context(
        _quote(20.0, pct=0.0), daily_bars=bars,
        baseline_amount=1.5e8, moment=MOMENT)
    assert ctx2["status"] == "insufficient_data"
    assert ctx2["return_20d_pct"] is None
    assert ctx2["range_position_20d_pct"] is None
    assert ctx2["breakout_20d"] is False
    assert any("复权口径不可比" in m for m in ctx2["missing"])


def test_one_bar_is_not_a_20d_range_breakout():
    bars = _bars([10.0])
    ctx = trend_svc.compute_trend_context(
        _quote(10.4), daily_bars=bars, baseline_amount=1.5e8,
        moment=MOMENT)
    assert ctx["breakout_20d"] is False
    assert ctx["range_position_20d_pct"] is None
    assert ctx["range_high_20d"] is None
    assert ctx["kind"] == "insufficient_data"
    assert "突破近20日区间" not in ctx["label"]
    assert ctx["segment"]["sessions"] == 1
    assert any("已有1个交易日" in m for m in ctx["missing"])
    assert "已有1个已完成交易日" in ctx["text"]
    assert "样本不足" in ctx["text"]


def test_decline_then_down_day_is_not_rebound():
    q, bars = _rebound()
    last = bars[-1]["close"]
    q_down = _quote(round(last * 0.96, 2), pct=-4.0)
    ctx = trend_svc.compute_trend_context(
        q_down, daily_bars=bars, baseline_amount=3e8, moment=MOMENT)
    assert ctx["kind"] == "decline_continuation"
    assert "延续下跌" in ctx["label"]
    assert "反弹" not in ctx["label"]
    card = card_svc.build_card(q_down, trend=ctx)
    assert "连续下跌后反弹" not in card["plain_summary"]
    assert any("延续下跌" in r for r in card["risks"])


def test_sina_minute_bars_parse_and_cutoff():
    text = ('[{"day":"2026-12-03 09:45:00","open":"15.0",'
            '"high":"15.4","low":"14.9","close":"15.3",'
            '"volume":"1000"},'
            '{"day":"2026-12-03 13:30:00","open":"15.8",'
            '"high":"15.98","low":"15.7","close":"15.9",'
            '"volume":"2000"},'
            '{"day":"2026-12-03 15:00:00","open":"15.9",'
            '"high":"16.5","low":"15.5","close":"15.6",'
            '"volume":"3000"}]')
    bars = trend_svc.parse_sina_minute_bars(text)
    assert len(bars) == 3 and bars[1]["high"] == 15.98
    assert trend_svc.parse_sina_minute_bars("[]") == []
    assert trend_svc.parse_sina_minute_bars("garbage") == []
    q, daily = _breakout()
    q = dict(q, price=15.9, prev_close=14.71, pct=8.09)
    ctx = trend_svc.compute_trend_context(
        q, daily_bars=daily, intraday_points=bars,
        intraday_source="sina_15min", intraday_interval_minutes=15,
        moment="2026-12-03 14:00:00")
    # 15:00 bar is after the cutoff: high stays 15.98, not 16.5.
    assert ctx["intraday"]["count"] == 2
    assert ctx["intraday"]["high"] == 15.98
    assert ctx["intraday"]["low"] == 14.9
    assert ctx["intraday"]["source"] == "sina_15min"
    assert ctx["intraday"]["interval_minutes"] == 15
    assert ctx["intraday"]["near_high"] is True
    assert "sina_15min" in ctx["text"]
    assert "15分钟bar" in ctx["text"]


def test_intraday_spike_fade_fields():
    q, daily = _breakout()
    q = dict(q, price=10.2, prev_close=10.0, pct=2.0)
    points = [{"time": "2026-12-03 10:00:00", "price": 10.8,
               "high": 10.9, "low": 10.1, "close": 10.8},
              {"time": "2026-12-03 14:00:00", "price": 10.2,
               "high": 10.3, "low": 10.15, "close": 10.2}]
    ctx = trend_svc.compute_trend_context(
        q, daily_bars=daily, intraday_points=points, moment=MOMENT)
    intra = ctx["intraday"]
    assert intra["high"] == 10.9 and intra["low"] == 10.1
    assert intra["near_high"] is False
    assert intra["fade_pp"] == 7.0
    assert intra["spike_fade"] is True
    assert "冲高回落" in ctx["text"]


def test_fetch_trend_falls_back_to_sina_minute(monkeypatch):
    from app import database
    monkeypatch.setattr(database, "intraday_stock_series",
                        lambda code, moment: [])
    monkeypatch.setattr(database, "same_time_amount_baseline",
                        lambda moment: ({}, {}))
    trend_svc._cache.clear()
    q, daily = _breakout()
    q = dict(q, symbol="sz002439", code="002439")
    bars = [{"time": "2026-12-03 13:30:00", "price": 15.9,
             "open": 15.8, "high": 15.98, "low": 15.7,
             "close": 15.9, "volume": 2000}]
    ctx = trend_svc.fetch_trend_context(
        q, moment=MOMENT,
        daily_fetcher=lambda sym, count=80: (sym, daily, "test"),
        ths_fetcher=lambda sym: [],
        minute_fetcher=lambda sym, scale, datalen: bars)
    assert ctx["intraday"]["source"] == "sina_15min"
    assert ctx["intraday"]["high"] == 15.98
    assert ctx["sources"]["intraday"] == "sina_15min"


def test_fetch_trend_prefers_persisted_snapshot(monkeypatch):
    from app import database
    monkeypatch.setattr(
        database, "intraday_stock_series",
        lambda code, moment: [{"time": "2026-12-03 10:00:00",
                               "price": 10.2, "amount": 1e8}])
    monkeypatch.setattr(database, "same_time_amount_baseline",
                        lambda moment: ({}, {}))
    q, daily = _breakout()

    def _boom(sym, scale, datalen):
        raise AssertionError("minute fetch must not run")

    ctx = trend_svc.fetch_trend_context(
        q, moment=MOMENT,
        daily_fetcher=lambda sym, count=80: (sym, daily, "test"),
        ths_fetcher=lambda sym: (_ for _ in ()).throw(
            AssertionError("ths fetch must not run")),
        minute_fetcher=_boom)
    assert ctx["intraday"]["source"] == "persisted_snapshot"
    assert ctx["intraday"]["count"] == 1


THS_SAMPLE = (
    'quotebridge_v6_time_hs_002439_last({"hs_002439":'
    '{"name":"x","pre":"14.71","date":"20261203",'
    '"data":"0930,14.49,30440592,14.490,2100800;'
    '1330,15.98,50000000,15.200,3200000;'
    '1500,15.66,18608800,15.244,1188300",'
    '"dotsCount":242}})')


def test_ths_time_parse_and_cutoff():
    points = trend_svc.parse_ths_time(THS_SAMPLE)
    assert len(points) == 3
    assert points[0]["time"] == "2026-12-03 09:30:00"
    assert points[1]["price"] == 15.98
    assert points[-1]["price"] == 15.66
    assert trend_svc.parse_ths_time("garbage") == []
    assert trend_svc.parse_ths_time("") == []
    q, daily = _breakout()
    q = dict(q, price=15.9, prev_close=14.71, pct=8.09)
    ctx = trend_svc.compute_trend_context(
        q, daily_bars=daily, intraday_points=points,
        intraday_source="ths_time", intraday_interval_minutes=1,
        moment="2026-12-03 14:00:00")
    # 15:00 point is after the cutoff.
    assert ctx["intraday"]["count"] == 2
    assert ctx["intraday"]["high"] == 15.98
    assert ctx["intraday"]["source"] == "ths_time"
    assert "ths_time" in ctx["text"]


def test_fetch_trend_ths_before_sina_and_date_gate(monkeypatch):
    from app import database
    monkeypatch.setattr(database, "intraday_stock_series",
                        lambda code, moment: [])
    monkeypatch.setattr(database, "same_time_amount_baseline",
                        lambda moment: ({}, {}))
    trend_svc._cache.clear()
    q, daily = _breakout()
    q = dict(q, symbol="sz002439", code="002439")
    ths_points = trend_svc.parse_ths_time(THS_SAMPLE)
    ctx = trend_svc.fetch_trend_context(
        q, moment=MOMENT,
        daily_fetcher=lambda sym, count=80: (sym, daily, "test"),
        ths_fetcher=lambda sym: ths_points,
        minute_fetcher=lambda sym, scale, datalen: (_ for _ in ())
        .throw(AssertionError("sina must not run")))
    assert ctx["intraday"]["source"] == "ths_time"
    assert ctx["intraday"]["interval_minutes"] == 1
    assert ctx["sources"]["intraday"] == "ths_time"
    # THS latest-session date != moment date (replay): fall
    # through to Sina instead of using the wrong day.
    trend_svc._cache.clear()
    bars = [{"time": "2026-12-03 13:30:00", "price": 15.9,
             "high": 15.98, "low": 15.7, "close": 15.9}]
    stale = [dict(p, time=p["time"].replace("2026-12-03",
                                             "2026-12-02"))
             for p in ths_points]
    ctx = trend_svc.fetch_trend_context(
        q, moment=MOMENT,
        daily_fetcher=lambda sym, count=80: (sym, daily, "test"),
        ths_fetcher=lambda sym: stale,
        minute_fetcher=lambda sym, scale, datalen: bars)
    assert ctx["intraday"]["source"] == "sina_15min"
    # THS failure degrades independently to Sina.
    trend_svc._cache.clear()

    def _ths_boom(sym):
        raise OSError("ths down")

    ctx = trend_svc.fetch_trend_context(
        q, moment=MOMENT,
        daily_fetcher=lambda sym, count=80: (sym, daily, "test"),
        ths_fetcher=_ths_boom,
        minute_fetcher=lambda sym, scale, datalen: bars)
    assert ctx["intraday"]["source"] == "sina_15min"
