"""2026-12-08 validation batch: logic boundaries + degradation +
parallel-fetch structure. Covers the Gemini-plan acceptance items
merged into the local package: risk veto, discipline thresholds
incl. float precision, news weights/negation, ex-rights backtest
hand reconciliation + no-lookahead, source-down degradation,
cross-module code/event alignment. No network: every external leg
is monkeypatched."""
import os
import sys
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["GUANLAN_NO_COLLECT"] = "1"

import pytest
from fastapi.testclient import TestClient

from app import database, main
from app.services import (
    ai_analysis as ai,
)
from app.services import (
    anomaly_reasons,
    calibration,
    capital,
    datacenter,
    discipline,
    event_calendar,
    screener,
    symbols,
    webhook,
)
from app.services import (
    backtest as bt,
)
from app.services import (
    evidence as ev,
)
from app.sources import news as news_src

TZ = ZoneInfo("Asia/Shanghai")


def _stock(code="000001", **kw):
    base = {"symbol": "sz" + code, "code": code, "name": "测试股",
            "price": 11.0, "pct": 10.0, "amount": 2e9, "high": 11.0,
            "low": 10.2, "open": 10.5, "prev_close": 10.0,
            "turnover": 8.0, "per": 10.0, "pb": 1.2,
            "mktcap": 5e7, "nmc": 4e7}
    base.update(kw)
    return base


# ---- 风控一票否决 / 排雷边界 ----
def test_risk_veto_st_and_red_lines():
    # ST vetoes both boards however strong the tape looks.
    assert ai.short_score(_stock(name="ST测试", pct=9.9)) is None
    assert ai.long_score(_stock(name="*ST测试", pct=2.0)) is None
    # Red lines exclude even when everything else is clean.
    clean = {"deducted_profit": 1e8, "net_profit": 1e8, "ocf": 1e8,
             "goodwill_ratio_pct": 5, "debt_ratio_pct": 40}
    assert ai.long_risk_screen(_stock(), clean)["verdict"] == "pass"
    assert ai.long_risk_screen(
        _stock(), {**clean, "deducted_profit": -1})["verdict"] \
        == "exclude"
    assert ai.long_risk_screen(
        _stock(), {**clean, "goodwill_ratio_pct": 51})["verdict"] \
        == "exclude"
    # Exact boundaries are NOT red lines (strict >).
    edge = ai.long_risk_screen(
        _stock(), {**clean, "goodwill_ratio_pct": 50,
                   "debt_ratio_pct": 80, "deducted_growth_pct": -30})
    assert edge["verdict"] == "penalty" and edge["penalty"] == 10
    edge30 = ai.long_risk_screen(
        _stock(), {**clean, "goodwill_ratio_pct": 30})
    assert edge30["verdict"] == "pass"
    # Missing summary downgrades with penalty, never passes as safe.
    missing = ai.long_risk_screen(_stock(), None)
    assert missing["verdict"] == "downgrade" and missing["penalty"] == 8


def test_resonance_threshold_cap_and_missing():
    stocks = [_stock("000001"), _stock("000002"),
              _stock("000003", pct=1.0, price=10.1, high=10.2)]
    sectors = {"gn_x": {"kind": "concept", "name": "测试概念",
                        "pct": 5.0, "leader": "测试股",
                        "leader_pct": 10.0}}
    members = {c: ["gn_x"] for c in ("000001", "000002", "000003")}
    out = ai.resonance_map(stocks, sectors, members)
    # 2 limit-up in sector -> 2*2 = 4, also for the non-limit member.
    assert out["000003"]["score"] == 4.0
    assert out["000003"]["missing"] is False
    # Only 1 limit-up -> below threshold, zero but not missing.
    one = ai.resonance_map(stocks[:1] + stocks[2:], sectors, members)
    assert one["000003"]["score"] == 0.0
    assert one["000003"]["missing"] is False
    # No membership -> missing, never guessed.
    none = ai.resonance_map(stocks, sectors, {})
    assert none["000001"] == {"score": 0.0, "missing": True,
                              "evidence": []}
    # Cap: 10 limit-up members still score 8.
    many = [_stock(f"0000{i:02d}") for i in range(1, 11)]
    capped = ai.resonance_map(
        many, sectors, {s["code"]: ["gn_x"] for s in many})
    assert capped["000001"]["score"] == 8.0


def test_sentiment_gate_boundaries():
    stocks = [_stock("000001"), _stock("000002")]
    for temp, threshold in ((19.9, 45), (20, 35), (34.9, 35),
                            (35, None), (None, None)):
        data = ai.build_picks(stocks, {},
                              sentiment_temperature=temp)
        assert data["sentiment_gate"]["threshold"] == threshold


# ---- 评分分桶 ----
def test_calibration_bucket_boundaries():
    assert calibration._tertile_thresholds([1, 2]) is None
    assert calibration._bucket(5, None) is None
    assert calibration._bucket(None, (1, 2)) is None
    # Ties at both cuts land in mid, never force-split.
    assert calibration._bucket(7, (7, 7)) == "mid"
    assert calibration._bucket(1, (1, 2)) == "low"    # <= p33
    assert calibration._bucket(2, (1, 2)) == "high"   # >= p66
    assert calibration._bucket(1.5, (1, 2)) == "mid"
    # Min-sample boundary: 19 labelled insufficient, 20 ok.
    pairs = [(1.0, 0.5)] * 19
    assert calibration._stats(pairs, 20)["status"] \
        == "insufficient_data"
    assert calibration._stats(pairs + [(1.0, 0.5)], 20)["status"] \
        == "ok"
    # Volume categories incl. score fallbacks.
    def vol(score=None, kind=None, missing=False):
        part = {"missing": missing}
        if score is not None:
            part["score"] = score
        if kind:
            part["evidence"] = [{"kind": kind}]
        return {"breakdown": {"volume": part}}
    assert calibration.volume_category(vol(kind="main_entry")) \
        == "entry"
    assert calibration.volume_category(vol(score=5)) == "entry"
    assert calibration.volume_category(vol(score=3)) == "dip"
    assert calibration.volume_category(vol(score=-7)) == "exit"
    assert calibration.volume_category(vol(score=0)) == "neutral"
    assert calibration.volume_category(vol(missing=True)) is None


# ---- 纪律阈值边界含浮点精度 ----
def _pos(**kw):
    base = {"id": 1, "symbol": "sz000001", "code": "000001",
            "name": "测试股", "shares": 100, "cost": 10.0,
            "status": "open", "stop_loss": None}
    base.update(kw)
    return base


def _kinds(report):
    return {a["kind"] for a in report["alerts"]}


def test_discipline_float_exact_boundaries(tmp_path):
    database.init_db(str(tmp_path / "t.db"))
    # cost 10 -> 9.3 is exactly -7% but computes as
    # -6.999999999999995; the loss line must still trigger.
    out = discipline.evaluate(
        positions=[_pos()], stocks={"000001": {"price": 9.3}},
        assets=100000)
    assert "loss_warn" in _kinds(out)
    # +7% take-profit: 10.7 computes as 6.999999999999984.
    out = discipline.evaluate(
        positions=[_pos(take_profit_pct=7)],
        stocks={"000001": {"price": 10.7}}, assets=100000)
    assert "take_profit" in _kinds(out)
    # Weight exactly 30% does not warn (strict >), 50% warns but
    # is not strong, just above 50% is strong.
    out = discipline.evaluate(
        positions=[_pos(shares=3000)],
        stocks={"000001": {"price": 10.0}}, assets=100000)
    assert not (_kinds(out) & {"weight_warn", "weight_strong"})
    out = discipline.evaluate(
        positions=[_pos(shares=5000)],
        stocks={"000001": {"price": 10.0}}, assets=100000)
    assert "weight_warn" in _kinds(out)
    assert "weight_strong" not in _kinds(out)
    out = discipline.evaluate(
        positions=[_pos(shares=5001)],
        stocks={"000001": {"price": 10.0}}, assets=100000)
    assert "weight_strong" in _kinds(out)
    # Stop line equality triggers; a tick above does not.
    out = discipline.evaluate(
        positions=[_pos(stop_loss=9.5)],
        stocks={"000001": {"price": 9.5}}, assets=100000)
    assert "stop_broken" in _kinds(out)
    out = discipline.evaluate(
        positions=[_pos(stop_loss=9.5)],
        stocks={"000001": {"price": 9.51}}, assets=100000)
    assert "stop_broken" not in _kinds(out)
    # Trailing: peak 12 vs cost 10 is exactly +20% activation
    # (computes 19.999...996); trigger 12*0.95=11.4 (computes
    # 11.399...999) must fire at price exactly 11.4.
    out = discipline.evaluate(
        positions=[_pos(peak_price=12.0, trailing_activate_pct=20,
                        trailing_drawdown_pct=5)],
        stocks={"000001": {"price": 11.4}}, assets=100000)
    assert "trailing_lock" in _kinds(out)
    out = discipline.evaluate(
        positions=[_pos(peak_price=12.0, trailing_activate_pct=20,
                        trailing_drawdown_pct=5)],
        stocks={"000001": {"price": 11.41}}, assets=100000)
    assert "trailing_lock" not in _kinds(out)
    # Sentiment cap mapping boundaries.
    assert discipline.sentiment_cap_pct(19.9) == 30.0
    assert discipline.sentiment_cap_pct(20) == 50.0
    assert discipline.sentiment_cap_pct(35) == 70.0
    assert discipline.sentiment_cap_pct(60) == 85.0
    assert discipline.sentiment_cap_pct(None) is None


def test_discipline_global_alert_notify_dedupe(tmp_path, monkeypatch):
    # Industry concentration is a global alert (position_id=None);
    # notify must not crash on it and must dedupe per day.
    database.init_db(str(tmp_path / "t.db"))
    discipline.create({"code": "000001", "shares": 100, "cost": 10,
                       "industry": "半导体", "total_assets": 100000})
    sent = []
    monkeypatch.setattr(webhook, "configured", lambda: True)
    monkeypatch.setattr(
        webhook, "send_text_async",
        lambda text: sent.append(text) or {"status": "queued"})
    stocks = {"000001": {"price": 10.0, "name": "测试股"}}
    discipline.notify_new_alerts(stocks)
    discipline.notify_new_alerts(stocks)
    assert len(sent) == 1
    assert "集中度" in sent[0]


# ---- 新闻权重与否定词 ----
def test_news_negation_and_rating_words():
    def scored(text):
        return news_src.score_item(
            {"text": text, "source": "sina", "stocks": []})["score"]
    # Negated catalysts never score as catalysts.
    assert scored("公司暂无回购计划") <= 0
    assert scored("公司未开展相关业务合作") <= 0
    # Broker rating language is not a buyback/增持 catalyst.
    assert scored("机构维持增持评级") == 0
    # Negative keyword vetoes a weak positive (<6)...
    assert scored("净利润增长但大股东减持") == 0
    # ...but not a strong multi-catalyst item (>=6).
    assert scored("降息叠加证监会政策，公司获重大合同，大股东减持") >= 6
    # IRM boilerplate non-answer is penalised.
    assert news_src.score_item({
        "text": "如有进展将及时披露，请查阅公告", "source": "irm",
        "stocks": []})["score"] < 0


def test_news_weights_policy_rumor_unknown():
    now = datetime(2026, 12, 7, 15, 0, tzinfo=TZ)
    stocks = [_stock()]
    def item(cred, score=8, text="测试股重大合同"):
        return {"text": text, "credibility": cred, "score": score,
                "time": "2026-12-07 14:00:00", "source": "x",
                "stocks": [{"symbol": "sz000001"}]}
    # Policy: 8 * 0.5 * 0.85 = 3.4, labelled 政策方向.
    out = ai.news_scores([item("policy")], stocks, now=now)
    assert out["000001"]["score"] == 3.4
    assert out["000001"]["evidence"][0]["label"] == "政策方向"
    # Rumor: shown, zero points however large the catalyst score.
    out = ai.news_scores(
        [item("rumor_unverified", score=99)], stocks, now=now)
    assert out["000001"]["score"] == 0.0
    assert out["000001"]["evidence"][0]["label"] == "传闻未证实"
    # Unknown/missing credibility: zero points, labelled, never
    # defaulted to media weight or 利好催化.
    for cred in ("", None, "mystery"):
        out = ai.news_scores([item(cred)], stocks, now=now)
        assert out["000001"]["score"] == 0.0
        assert out["000001"]["evidence"][0]["label"] == "未标注来源"
    assert ev.classify({"text": "x", "credibility": "mystery"}) \
        == "未标注来源"
    # Clarification denial subtracts regardless of credibility.
    out = ai.news_scores(
        [item("official", score=0,
              text="测试股澄清公告：不存在重大重组")],
        stocks, now=now)
    assert out["000001"]["score"] == -6.0


def test_reason_card_policy_context_and_after_wording():
    ts = int(datetime(2026, 12, 7, 10, 0, tzinfo=TZ).timestamp())
    anomaly = {"code": "000001", "name": "测试股", "kind": "surge",
               "ts": ts, "pct": 5.0, "price": 10.5}
    policy = {"text": "政策支持半导体行业发展", "source": "cctv_policy",
              "credibility": "policy", "time": "2026-12-07 09:00:00",
              "stocks": []}
    out = anomaly_reasons.build_cards(
        [anomaly], [policy], board_map={
            "000001": {"board_name": "半导体"}})
    card = out["cards"][0]
    assert card["conclusion"] == "仅政策上下文"
    assert card["evidence"] == []
    assert len(card["policy_context"]) == 1
    # Catalyst published only after the anomaly: conclusion may
    # cite it, but wording must not claim it was known before.
    after = {"text": "测试股获重大合同", "source": "announcement",
             "credibility": "official", "time": "2026-12-07 11:00:00",
             "stocks": [{"symbol": "sz000001"}]}
    card = anomaly_reasons.build_cards([anomaly], [after])["cards"][0]
    assert card["evidence"][0]["relation"] == "异动后发布"
    assert "不能倒推" in card["conclusion_detail"]


# ---- 回测复权手工对账 / 真实成本 / 择时 / 防未来函数 ----
def _bar(day, open_, close, raw_open=None, raw_close=None):
    return {"date": day, "open": open_, "close": close,
            "high": max(open_, close), "low": min(open_, close),
            "volume": 1e6,
            "raw_open": open_ if raw_open is None else raw_open,
            "raw_close": close if raw_close is None else raw_close}


def test_backtest_exrights_hand_reconciliation():
    # 10转10 split mid-hold. Hand calc: buy 9000 @11 = 99000,
    # commission max(99000*0.025%, 5) = 24.75. After split raw
    # halves to 5.5 but qfq stays 11, so continuous sell price is
    # 11 again: gross 99000, commission 24.75, stamp 49.50.
    # Return = 98925.75 / 99024.75 - 1 = -0.10%. Total fees 99.00.
    bars = []
    day = datetime(2026, 9, 1)
    def d(i):
        return (day + timedelta(days=i)).date().isoformat()
    for i in range(55):
        bars.append(_bar(d(i), 10.0, 10.0))
    bars.append(_bar(d(55), 10.0, 11.0))          # limit-up signal
    bars.append(_bar(d(56), 11.0, 11.0))          # buy at open t+1
    bars.append(_bar(d(57), 11.0, 11.0))
    bars.append(_bar(d(58), 11.0, 11.0))
    for i in range(59, 70):                        # split: raw 5.5
        bars.append(_bar(d(i), 11.0, 11.0,
                         raw_open=5.5, raw_close=5.5))
    out = bt.run_backtest(
        bars, "limit_up_next", symbol="sz000001",
        cost_model=dict(bt.DEFAULT_COST_MODEL))
    assert out["trades"] == 1
    trade = out["trade_list"][0]
    # No lookahead: signal close d55, fill open d56, never d55.
    assert trade["date"] == d(56)
    assert trade["shares"] == 9000
    assert trade["entry_fees"] == 24.75
    assert trade["exit_price"] == 11.0
    assert trade["commission"] == 24.75
    assert trade["stamp_tax"] == 49.5
    assert trade["return_pct"] == -0.1
    assert out["total_fees"] == 99.0
    # Equity never fakes a -50% crash across the split.
    assert min(e["equity"] for e in out["equity_curve"]) > 99000


def test_backtest_real_costs_and_timing_boundaries():
    # Min commission binds on small trades; stamp tax sell-side only.
    assert bt._fees(1000, "buy", bt.DEFAULT_COST_MODEL) == (5.0, 0.0)
    assert bt._fees(1000, "sell", bt.DEFAULT_COST_MODEL) == (5.0, 0.5)
    assert bt._fees(100000, "sell", bt.DEFAULT_COST_MODEL) \
        == (25.0, 50.0)
    assert bt._fees(100000, "buy", None) == (0.0, 0.0)
    day = "2026-12-07"
    # Missing timing data blocks entries; equality rules differ by
    # mode: sentiment >= threshold passes, index close == MA20 does
    # not (strict >).
    assert bt._timing_pass(
        {"mode": "sentiment", "threshold": 50, "series": {}},
        day) == (False, "timing_data_missing")
    assert bt._timing_pass(
        {"mode": "sentiment", "threshold": 50,
         "series": {day: 50}}, day) == (True, None)
    assert bt._timing_pass(
        {"mode": "index_ma20",
         "series": {day: {"close": 10, "ma20": 10}}},
        day) == (False, "index_below_ma20")
    # Adjusted-only bars never fill (missing raw open).
    bars = [_bar((datetime(2026, 9, 1)
                  + timedelta(days=i)).date().isoformat(),
                 10.0, 10.0) for i in range(55)]
    bars.append(_bar("2026-10-26", 10.0, 11.0))
    for i in range(27, 40):
        b = _bar(f"2026-10-{i}", 11.0, 11.0)
        b["adjusted"] = True
        del b["raw_open"], b["raw_close"]
        bars.append(b)
    out = bt.run_backtest(bars, "limit_up_next", symbol="sz000001")
    assert out["trades"] == 0
    assert out["orders"][0]["status"] == "unfilled"
    assert out["orders"][0]["reason"] == "missing_raw_open"


# ---- 缺数据降级 / 数据源中断不白屏 ----
def test_capital_all_legs_down_degrades(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("source down")
    monkeypatch.setattr(capital.sina, "fetch_symbol_list", boom)
    monkeypatch.setattr(capital, "_latest_trade_date", boom)
    monkeypatch.setattr(capital, "_latest_block_trades", boom)
    monkeypatch.setattr(capital.fund_flow, "get_fund_flow", boom)
    out = capital.build_signals([])
    assert set(out["errors"]) == {"snapshot", "billboard",
                                  "block_trade", "fund_flow"}
    assert out["institution_net_buy"] == []
    assert out["volume_signals"]["main_entry"] == []
    assert out["northbound"]["status"] == "discontinued"


def test_calendar_one_category_down_others_ok(monkeypatch):
    def fake_fetch_all(report, *a, **k):
        if report == "RPT_LIFT_STAGE":
            raise RuntimeError("unlock down")
        return [], 0
    monkeypatch.setattr(datacenter, "fetch_all", fake_fetch_all)
    monkeypatch.setattr(datacenter, "fetch_report",
                        lambda *a, **k: ([], 0))
    event_calendar._cache.clear()
    out = event_calendar.fetch_calendar(days=7, codes=None)
    assert out["categories"]["unlock"]["status"] == "source_down"
    assert out["categories"]["earnings"]["status"] == "no_data"
    assert set(out["categories"]) == set(event_calendar.CATEGORIES)


def test_news_one_source_down_others_remain(monkeypatch):
    def item(source, cred):
        return lambda: [{"text": f"{source}重大合同", "source": source,
                         "credibility": cred, "id": source,
                         "time": "2026-12-07 10:00:00",
                         "stocks": [{"symbol": "sz000001"}]}]
    def boom():
        raise RuntimeError("down")
    monkeypatch.setattr(news_src, "fetch_sina_news", boom)
    for name, cred in (("fetch_wscn_news", "media"),
                       ("fetch_ths_news", "media"),
                       ("fetch_announcements", "official"),
                       ("fetch_irm_replies", "company"),
                       ("fetch_rumor_articles", "rumor_unverified"),
                       ("fetch_weibo_hot", "social"),
                       ("fetch_cctv_policy", "policy"),
                       ("fetch_local_policy", "local_policy")):
        monkeypatch.setattr(news_src, name, item(name, cred))
    items, errors = news_src.fetch_all_news(min_score=0)
    assert "sina" in errors
    assert len(items) == 8


def test_picks_missing_sources_labelled_not_blocked():
    data = ai.build_picks([_stock()], {}, news_items=None,
                          capital_maps=None)
    top = data["short"][0]
    assert top["breakdown"]["news"]["missing"] is True
    assert top["breakdown"]["institution"]["missing"] is True
    assert top["breakdown"]["resonance"]["missing"] is True
    assert "板块共振" in data["model"]


def test_reason_cards_no_anomalies_skips_board_mapping(
        tmp_path, monkeypatch):
    database.init_db(str(tmp_path / "t.db"))
    def boom(*a, **k):
        raise AssertionError("board mapping must not be fetched")
    monkeypatch.setattr(datacenter, "board_mapping", boom)
    monkeypatch.setattr(main.state, "anomalies", [])
    monkeypatch.setattr(main.state, "news", [])
    with TestClient(main.app) as client:
        r = client.get("/api/v1/anomalies/reason-cards")
    assert r.status_code == 200
    body = r.json()
    assert body["cards"] == [] and body["count"] == 0
    assert body["board_mapping"]["skipped"] is True


def test_screener_missing_and_boundaries():
    stocks = [
        {"code": "000001", "name": "甲", "price": 10, "pct": 2.0,
         "amount": 5e8, "per": 20.0},
        {"code": "000002", "name": "乙", "price": 10, "pct": 3.0,
         "amount": 6e8, "per": None},
        {"code": "000003", "name": "ST丙", "price": 10, "pct": 9.0,
         "amount": 9e8, "per": 5.0},
    ]
    out = screener.run_screen(stocks, [
        {"field": "pct", "op": ">=", "value": 2.0},
        {"field": "per", "op": "<=", "value": 20.0},
        {"field": "exclude_st", "op": "=", "value": True}])
    # Equality passes both >= and <=; missing PE excluded+counted;
    # ST excluded.
    assert [r["code"] for r in out["results"]] == ["000001"]
    assert out["missing_quote_excluded"] >= 1


# ---- 跨模块代码/事件对齐 ----
def test_code_alignment_across_modules(tmp_path):
    assert symbols.code_to_symbol("920001") == "bj920001"
    assert symbols.code_to_symbol("600519") == "sh600519"
    assert symbols.code_to_symbol("000001") == "sz000001"
    assert symbols.normalize_ashare_symbol("sh000001") == ""
    assert symbols.linked_stock_codes(
        {"stocks": [{"symbol": "sh000001"},
                    {"symbol": "sz000001"}]}) == {"000001"}
    # Backtest keeps index symbols (timing benchmark leg).
    assert bt.normalize_symbol("sh000300") == "sh000300"
    assert bt.normalize_symbol("920001") == "bj920001"
    # Alerts/positions/watchlist reject index symbols.
    from app.services import alerts
    with pytest.raises(ValueError):
        alerts.normalize_symbol("sh000001")
    database.init_db(str(tmp_path / "t.db"))
    with TestClient(main.app) as client:
        assert client.post(
            "/api/v1/watchlist",
            json={"symbol": "sh000001"}).status_code == 400
        r = client.post("/api/v1/watchlist",
                        json={"symbol": "920001"})
        assert r.status_code == 200
        assert r.json()["symbol"] == "bj920001"


def test_event_time_alignment_boundaries():
    item = {"text": "x", "time": "2026-12-07 14:30:00",
            "first_seen_at": "2026-12-07 15:30:00",
            "credibility": "media", "score": 6}
    # Effective time is max(published, first_seen): exactly at the
    # moment counts, one second before does not.
    assert ev.as_of_filter([item], "2026-12-07 15:30:00") == [item]
    assert ev.as_of_filter([item], "2026-12-07 15:29:59") == []
    # Window start is inclusive, matching news_scores.
    old = {"text": "y", "time": "2026-12-06 15:30:00",
           "first_seen_at": "2026-12-06 15:30:00",
           "credibility": "media", "score": 6}
    assert ev.as_of_filter([old], "2026-12-07 15:30:00") == [old]
    # No ingested time: conservatively excluded from replay.
    unknown = {"text": "z", "time": "2026-12-06 15:30:00",
               "credibility": "media", "score": 6}
    assert ev.as_of_filter([unknown], "2026-12-07 15:30:00") == []


# ---- 性能结构: 并行抓取确定性 ----
def test_calendar_categories_parallel(monkeypatch):
    def slow_fetch_all(report, *a, **k):
        time.sleep(0.15)
        return [], 0
    def slow_report(*a, **k):
        time.sleep(0.15)
        return [], 0
    monkeypatch.setattr(datacenter, "fetch_all", slow_fetch_all)
    monkeypatch.setattr(datacenter, "fetch_report", slow_report)
    event_calendar._cache.clear()
    t0 = time.perf_counter()
    out = event_calendar.fetch_calendar(days=7, codes=None)
    elapsed = time.perf_counter() - t0
    # 6 categories x 0.15s sequential = 0.9s; 3 workers ~0.3-0.45s.
    assert elapsed < 0.75
    assert list(out["categories"]) == list(event_calendar.CATEGORIES)


def test_capital_legs_parallel(monkeypatch):
    def slow(*a, **k):
        time.sleep(0.15)
        raise RuntimeError("down")
    monkeypatch.setattr(capital.sina, "fetch_symbol_list", slow)
    monkeypatch.setattr(capital, "_latest_trade_date", slow)
    monkeypatch.setattr(capital, "_latest_block_trades", slow)
    monkeypatch.setattr(capital.fund_flow, "get_fund_flow", slow)
    t0 = time.perf_counter()
    out = capital.build_signals([])
    elapsed = time.perf_counter() - t0
    assert elapsed < 0.45  # 4 legs sequential would be 0.6s
    assert list(out["errors"]) == ["snapshot", "billboard",
                                   "block_trade", "fund_flow"]


def test_volume_signals_sector_index_correct():
    stocks = [_stock(f"0000{i:02d}", pct=5.0, price=10.5, high=10.5,
                     prev_close=10.0, sector_name="半导体")
              for i in range(1, 30)]
    sectors = {"gn_a": {"kind": "concept", "name": "半导体",
                        "pct": 2.0, "leader": "x", "leader_pct": 9}}
    out = capital.volume_signals(stocks, sectors=sectors)
    assert out["main_entry"]
    row = out["main_entry"][0]
    assert row["sector_name"] == "半导体"
    assert row["relative_strength"] == 3.0


# ---- Gemini补充: 涨跌停黄金集 ----
def test_limit_price_golden_set():
    from app.services import anomaly
    # (prev_close, code, name, up, down) hand-computed, half-up 0.01
    cases = [
        (10.05, "600000", "主板股", 11.06, 9.05),      # 10%
        (3.33, "000001", "主板股", 3.66, 3.00),
        (10.10, "600000", "ST主板", 10.61, 9.60),      # ST主板5%
        (10.03, "300001", "创业板", 12.04, 8.02),      # 20%
        (10.03, "300001", "ST创业板", 12.04, 8.02),    # 注册制ST仍20%
        (10.03, "688001", "科创板", 12.04, 8.02),
        (10.01, "920001", "北交所", 13.01, 7.01),      # 30%
        (10.01, "830001", "北交所", 13.01, 7.01),
    ]
    for prev, code, name, up, down in cases:
        assert anomaly.calc_limit_prices(prev, code, name) == (up, down)
    # N/C new stocks: no limit.
    assert anomaly.calc_limit_prices(10.0, "600000", "N新股") \
        == (None, None)
    assert anomaly.calc_limit_prices(10.0, "300001", "C新股") \
        == (None, None)
    assert anomaly.calc_limit_prices(0, "600000", "x") == (None, None)
    # Sealed exactly at limit price; one tick below is not.
    assert anomaly.is_limit_up(
        {"code": "600000", "name": "x", "prev_close": 10.05,
         "price": 11.06, "pct": 10.05})
    assert not anomaly.is_limit_up(
        {"code": "600000", "name": "x", "prev_close": 10.05,
         "price": 11.05, "pct": 9.95})
    # Historical board rules in backtest.
    assert bt.limit_ratio("sz300001", "2020-08-21") == 0.10
    assert bt.limit_ratio("sz300001", "2020-08-24") == 0.20
    assert bt.limit_ratio("bj920001", "2021-11-12") == 0.10
    assert bt.limit_ratio("bj920001", "2021-11-15") == 0.30
    assert bt.limit_ratio("sh600000", "2026-12-07", st=True) == 0.05


# ---- Gemini补充: 一句话否定词与负市盈率 ----
def test_screener_negation_and_negative_valuation():
    def conds(text):
        r = screener.parse_query(text)
        return [(c["field"], c["op"], c["value"])
                for c in r["conditions"]], r["unparsed"]
    assert conds("不要市盈率大于30的股票")[0] == [("per", "<=", 30.0)]
    assert conds("排除市盈率大于30")[0] == [("per", "<=", 30.0)]
    assert conds("不要涨停")[0] == [("exclude_limit_up", "=", True)]
    assert conds("不要市盈率介于10和30")[0] == [("per", "outside", 10.0)]
    got, unparsed = conds("市盈率不为负且小于20")
    assert got == [("per", ">", 0.0), ("per", "<", 20.0)]
    assert unparsed == []
    stocks = [
        {"code": "000001", "name": "亏损股", "price": 10, "pct": 1,
         "amount": 1e9, "per": -5, "pb": -1},
        {"code": "000002", "name": "正常股", "price": 10, "pct": 1,
         "amount": 1e9, "per": 10, "pb": 1},
    ]
    out = screener.run_screen(
        stocks, [{"field": "per", "op": "<", "value": 20}])
    assert [r["code"] for r in out["results"]] == ["000002"]
    assert out["invalid_valuation_excluded"] == 1
    out = screener.run_screen(
        stocks, [{"field": "pb", "op": "<", "value": 2}])
    assert [r["code"] for r in out["results"]] == ["000002"]
    # Explicitly screening for negative PE still works.
    out = screener.run_screen(
        stocks, [{"field": "per", "op": "<", "value": 0}])
    assert [r["code"] for r in out["results"]] == ["000001"]
    assert out["invalid_valuation_excluded"] == 0


# ---- Gemini补充: 9源逐源断源混沌 ----
@pytest.mark.parametrize("down_key,down_fn", [
    ("sina", "fetch_sina_news"),
    ("wallstreetcn", "fetch_wscn_news"),
    ("ths", "fetch_ths_news"),
    ("announcement", "fetch_announcements"),
    ("irm", "fetch_irm_replies"),
    ("rumor", "fetch_rumor_articles"),
    ("weibo_hot", "fetch_weibo_hot"),
    ("cctv_policy", "fetch_cctv_policy"),
    ("local_policy", "fetch_local_policy"),
])
def test_news_each_source_down_chaos(monkeypatch, down_key, down_fn):
    all_fns = ["fetch_sina_news", "fetch_wscn_news", "fetch_ths_news",
               "fetch_announcements", "fetch_irm_replies",
               "fetch_rumor_articles", "fetch_weibo_hot",
               "fetch_cctv_policy", "fetch_local_policy"]
    for fn in all_fns:
        if fn == down_fn:
            def boom():
                raise RuntimeError("chaos down")
            monkeypatch.setattr(news_src, fn, boom)
        else:
            monkeypatch.setattr(
                news_src, fn,
                lambda fn=fn: [{
                    "text": f"{fn}重大合同", "source": fn,
                    "credibility": "media", "id": fn,
                    "time": "2026-12-07 10:00:00",
                    "stocks": [{"symbol": "sz000001"}]}])
    items, errors = news_src.fetch_all_news(min_score=0)
    assert down_key in errors
    assert len(items) == 8


# ---- Gemini补充: 特殊时段竞价/午休/休市 ----
def test_special_sessions():
    from app import collector as collector_mod
    from app.services import auction, trading_calendar

    def at(day, h, m, s=0):
        return datetime(2026, 12, day, h, m, s, tzinfo=TZ)
    # 2026-12-08 is a Tuesday trading day; 12-05/06 weekend.
    assert trading_calendar.is_trading_day("2026-12-08")
    assert not trading_calendar.is_trading_day("2026-12-05")
    assert not trading_calendar.is_trading_day("2026-12-06")
    assert not trading_calendar.is_trading_day("2026-10-01")  # 国庆
    # Auction window 09:15-09:30 inclusive, trading days only.
    assert not auction.in_auction_window(at(8, 9, 14, 59))
    assert auction.in_auction_window(at(8, 9, 15))
    assert auction.in_auction_window(at(8, 9, 30))
    assert not auction.in_auction_window(at(8, 9, 30, 1))
    assert not auction.in_auction_window(at(5, 9, 20))  # Saturday
    # Trading window + lunch break.
    assert not collector_mod.in_trading_window(at(8, 9, 29, 59))
    assert collector_mod.in_trading_window(at(8, 9, 30))
    assert collector_mod.in_trading_window(at(8, 11, 30))
    assert not collector_mod.in_trading_window(at(8, 11, 30, 1))
    assert not collector_mod.in_trading_window(at(8, 12, 59))
    assert collector_mod.in_trading_window(at(8, 13, 0))
    assert collector_mod.in_trading_window(at(8, 15, 0))
    assert not collector_mod.in_trading_window(at(8, 15, 0, 1))
    # Collect grace: +2min after each close, then pause.
    assert collector_mod.in_collect_window(at(8, 11, 32))
    assert not collector_mod.in_collect_window(at(8, 11, 32, 1))
    assert collector_mod.in_collect_window(at(8, 15, 2))
    assert not collector_mod.in_collect_window(at(8, 15, 2, 1))
    assert not collector_mod.in_collect_window(at(6, 10, 0))  # Sunday


# ---- Gemini补充: 回测截断/T+1/涨跌停停牌不可成交/幸存者 ----
def test_backtest_truncation_no_lookahead():
    bars = []
    day = datetime(2026, 9, 1)
    def d(i):
        return (day + timedelta(days=i)).date().isoformat()
    for i in range(55):
        bars.append(_bar(d(i), 10.0, 10.0))
    bars.append(_bar(d(55), 10.0, 11.0))
    for i in range(56, 75):
        bars.append(_bar(d(i), 11.0, 11.0))
    full = bt.run_backtest(bars, "limit_up_next", symbol="sz000001",
                           cost_model=dict(bt.DEFAULT_COST_MODEL))
    assert full["trades"] == 1
    # Truncating future bars cannot change the completed trade;
    # mutating post-exit prices cannot either.
    trunc = bt.run_backtest(bars[:65], "limit_up_next",
                            symbol="sz000001",
                            cost_model=dict(bt.DEFAULT_COST_MODEL))
    assert trunc["trade_list"] == full["trade_list"]
    mutated = [dict(b) for b in bars]
    for b in mutated[65:]:
        b.update(open=20.0, close=20.0, raw_open=20.0,
                 raw_close=20.0)
    again = bt.run_backtest(mutated, "limit_up_next",
                            symbol="sz000001",
                            cost_model=dict(bt.DEFAULT_COST_MODEL))
    assert again["trade_list"][0] == full["trade_list"][0]
    assert "幸存者偏差" in full["data_limitations"]


def test_backtest_t1_limit_suspension_unfilled(monkeypatch):
    def flat_bars(n=80):
        return [_bar((datetime(2026, 9, 1)
                      + timedelta(days=i)).date().isoformat(),
                     10.0, 10.0) for i in range(n)]
    # T+1: exit signal on entry day itself cannot sell that day.
    monkeypatch.setattr(bt, "_signal",
                        lambda s, b, i, lim=0.1, **kw: i == 60)
    monkeypatch.setattr(bt, "_exit_signal",
                        lambda *a, **kw: True)
    out = bt.run_backtest(flat_bars(), "ma_breakout",
                          symbol="sh600000")
    assert out["trades"] == 1
    assert out["trade_list"][0]["date"] \
        < out["trade_list"][0]["exit_date"]
    # Limit-up open: buy unfilled.
    bars = flat_bars()
    bars[61] = _bar(bars[61]["date"], 11.0, 11.0)
    out = bt.run_backtest(bars, "ma_breakout", symbol="sh600000")
    assert out["trades"] == 0 and out["open_position"] is None
    assert out["orders"][0]["reason"] == "limit_up_open"
    # Suspended sell day defers, fills next tradable day.
    bars = flat_bars()
    bars[63] = {**bars[63], "volume": 0}
    monkeypatch.setattr(bt, "_exit_signal",
                        lambda s, b, i, e, h, **kw: i >= 61)
    out = bt.run_backtest(bars, "ma_breakout", symbol="sh600000")
    assert out["trades"] == 1
    sell = [o for o in out["orders"] if o["side"] == "sell"][0]
    assert sell["attempts"][0]["reason"] == "suspended"
    assert sell["status"] == "filled"
    # Limit-down open sell defers likewise.
    bars = flat_bars()
    bars[63] = _bar(bars[63]["date"], 9.0, 9.0)
    out = bt.run_backtest(bars, "ma_breakout", symbol="sh600000")
    sell = [o for o in out["orders"] if o["side"] == "sell"][0]
    assert sell["attempts"][0]["reason"] == "limit_down_open"
