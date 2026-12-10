"""P0 结论一致（2026-12-10）: 个股卡/短摘要/研报共用一个结论。

报告称模拟股79分、财务红线让正文写「彻底回避」，同一报告摘要却写
「确认了再谈加不加」。根源是短摘要只按分数生成姿态/仓位、不看红线
裁决。修复后三视图共用 shared_conclusion 推导：红线只给回避与理由，
突破只作观察，没有高低点证据不生成确认/失效位，分数不改。
"""
import re

from app.services import analysis_card as svc
from app.services.llm_report import validate_llm_content

_BANNED_ADD = ("加仓", "加不加", "确认了再谈", "左侧分批",
               "右侧趋势跟随", "回踩")


def _checks(red=False, ok_count=8):
    checks = [{"name": f"健康项{i}", "label": "健康", "status": "ok",
               "detail": "x"} for i in range(ok_count)]
    if red:
        checks.append({"name": "商誉/净资产（红黄线）", "label": "异常",
                       "status": "bad", "detail": "商誉过高"})
    else:
        checks.append({"name": "商誉/净资产（红黄线）", "label": "健康",
                       "status": "ok", "detail": "x"})
    return {"checks": checks, "report_period": "2026三季报"}


def _quote(**kw):
    quote = {"symbol": "sz000001", "code": "000001", "name": "模拟股",
             "price": 10.0, "pct": 6.0, "amount": 5e8,
             "high": 10.5, "low": 9.8, "per": 15.0, "pb": 1.5}
    quote.update(kw)
    return quote


def _trend(kind="volume_breakout", **kw):
    trend = {"status": "ok", "kind": kind,
             "label": "放量突破近20日区间" if kind == "volume_breakout"
             else "走势平稳",
             "score_delta": 4, "text": "走势对照", "judgment": "强",
             "range_high_20d": 9.9, "range_low_20d": 8.0}
    trend.update(kw)
    return trend


def _red_card():
    return svc.build_card(_quote(), financial=_checks(red=True),
                          trend=_trend())


def test_red_line_79_all_views_avoid_only():
    card = _red_card()
    # 复现原报告：79分且红线触发，分数不因结论修复而改动。
    assert card["score"] == 79.0
    assert card["verdict"] == "彻底回避（排雷红线：商誉/净资产（红黄线））"
    report = svc.build_report(card)
    assert report["score"] == card["score"]
    assert report["verdict"] == card["verdict"]
    assert report["plain_summary"] == card["plain_summary"]
    assert report["plain_summary"] == report["sections"][-2]["body"]
    blob = "\n".join([card["verdict"], card["plain_summary"],
                      card["script"]["basis"], *card["risks"],
                      report["verdict"],
                      *(s["body"] for s in report["sections"])])
    assert "彻底回避" in card["plain_summary"]
    assert "商誉/净资产（红黄线）" in card["plain_summary"]
    for banned in _BANNED_ADD + ("纳入观察", "轻仓", "等右侧确认"):
        assert banned not in blob, banned


def test_breakout_is_observe_only():
    card = svc.build_card(_quote(), financial=_checks(),
                          trend=_trend())
    assert card["score"] >= 65
    assert card["verdict"] == "纳入观察（放量突破只作观察，不追高）"
    report = svc.build_report(card)
    assert report["verdict"] == card["verdict"]
    assert report["score"] == card["score"]
    assert card["verdict"] in card["plain_summary"]
    blob = card["plain_summary"] + "\n".join(
        s["body"] for s in report["sections"])
    for banned in _BANNED_ADD + ("放量站稳才算确认",):
        assert banned not in blob, banned
    assert "突破与站稳只作观察" in report["sections"][4]["body"]


def test_downgrade_lock_summary_matches_verdict():
    card = svc.build_card(
        _quote(pct=4.0), financial=None,
        trend=_trend(kind="x", label="趋势", score_delta=20))
    assert card["score"] >= 65
    assert "数据缺失降级锁" in card["verdict"]
    assert card["verdict"] in card["plain_summary"]
    report = svc.build_report(card)
    assert report["verdict"] == card["verdict"]
    blob = card["plain_summary"] + report["sections"][4]["body"]
    for banned in ("加仓", "加不加", "确认了再谈"):
        assert banned not in blob, banned


def test_no_levels_without_high_low_evidence():
    quote = _quote()
    del quote["high"], quote["low"]
    card = svc.build_card(quote, financial=_checks(),
                          trend=_trend(kind="steady",
                                       range_low_20d=None))
    assert card["verdict"] == "纳入观察，右侧趋势跟随待确认"
    plain = card["plain_summary"]
    assert "不设确认位或失效位" in plain
    assert "不设失效位" in plain
    assert "近20日区间上沿9.9" in plain
    assert "下沿" not in plain  # 缺失的一沿不以0冒充
    assert not re.search(r"日内[高低]点\d", plain)
    report = svc.build_report(card)
    dim5 = report["sections"][4]["body"]
    assert "缺日内高点数据，不设确认位" in dim5
    assert "缺日内低点数据，不设失效位" in dim5
    for banned in ("关键位", "回踩"):
        assert banned not in plain + dim5, banned


def test_follow_pending_with_evidence_keeps_confirmation():
    card = svc.build_card(_quote(), financial=_checks(),
                          trend=_trend(kind="steady"))
    assert card["verdict"] == "纳入观察，右侧趋势跟随待确认"
    assert "确认了再谈加不加" in card["plain_summary"]
    dim5 = svc.build_report(card)["sections"][4]["body"]
    assert "放量站稳日内高点10.5" in dim5
    assert "跌破日内低点9.8" in dim5


def test_stale_verdict_cannot_upgrade_report_or_summary():
    card = _red_card()
    card["verdict"] = "纳入观察，右侧趋势跟随待确认"
    card["plain_summary"] = "确认了再谈加不加"
    assert "彻底回避" in svc.build_plain_summary(card)
    report = svc.build_report(card)
    assert report["verdict"].startswith("彻底回避")
    blob = report["plain_summary"] + "\n".join(
        s["body"] for s in report["sections"])
    for banned in _BANNED_ADD + ("纳入观察",):
        assert banned not in blob, banned


def test_llm_report_cannot_contradict_shared_conclusion():
    card = _red_card()
    ok, errors = validate_llm_content(
        "姿态纳入观察，确认了再谈加不加[f1]。", card)
    assert not ok
    assert any("结论与共用结论矛盾" in e for e in errors)
    ok, errors = validate_llm_content(
        "姿态彻底回避，排雷红线触发[f1]。", card)
    assert ok, errors
    breakout = svc.build_card(_quote(), financial=_checks(),
                              trend=_trend())
    ok, errors = validate_llm_content(
        "姿态纳入观察，确认后加仓[f1]。", breakout)
    assert not ok
    assert any("结论与共用结论矛盾" in e for e in errors)
