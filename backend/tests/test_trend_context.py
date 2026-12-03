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
