import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["GUANLAN_NO_COLLECT"] = "1"
os.environ["GUANLAN_DB"] = os.path.join(
    os.path.dirname(__file__), "test_guanlan.db")

from fastapi.testclient import TestClient

from app import main
from app.services import ai_analysis as ai
from app.sources import sina


def _stock(**kw):
    base = {"symbol": "sz000001", "code": "000001", "name": "测试股",
            "price": 10.0, "pct": 5.0, "amount": 2.5e9, "high": 10.0,
            "low": 9.5, "open": 9.6, "prev_close": 9.52, "turnover": 8.0,
            "per": 10.0, "pb": 1.2, "mktcap": 5e7, "nmc": 4e7}
    base.update(kw)
    return base


def test_parse_node_page_keeps_valuation_fields():
    rows = sina.parse_node_page(
        '[{"symbol":"sz000001","code":"000001","name":"平安银行",'
        '"trade":"10","changepercent":"5","amount":"2500000000",'
        '"high":"10","low":"9.5","open":"9.6","settlement":"9.52",'
        '"turnoverratio":"8","per":"10","pb":"1.2","mktcap":"50000000",'
        '"nmc":"40000000"}]')
    assert rows[0]["turnover"] == 8.0 and rows[0]["per"] == 10.0
    assert rows[0]["pb"] == 1.2 and rows[0]["mktcap"] == 5e7


def test_short_score_rules():
    score, reasons, risks = ai.short_score(_stock())
    # 动量5*2 + 成交>=20亿12 + 换手健康6 + 贴近日高6 = 34
    assert score == 34.0 and reasons and risks
    assert ai.short_score(_stock(name="ST测试")) is None
    hot = ai.short_score(_stock(pct=19.9, turnover=30.0))
    assert any("20cm" in r for r in hot[2])
    assert any("分歧" in r for r in hot[2])
    limit = ai.short_score(_stock(pct=10.0))
    assert any("涨停梯队" in r for r in limit[1])


def test_long_score_rules():
    score, reasons, risks = ai.long_score(_stock(pct=2.0, turnover=2.0))
    assert score > 50 and any("PE" in r for r in reasons) and risks
    assert ai.long_score(_stock(name="*ST测试")) is None
    assert ai.long_score(_stock(per=-5)) is None
    assert ai.long_score(_stock(per=80)) is None
    assert ai.long_score(_stock(pb=9)) is None
    assert ai.long_score(_stock(mktcap=1e6)) is None  # <300亿剔除


def test_build_picks_ranking_and_knowledge():
    stocks = [_stock(),
              _stock(symbol="sh600519", code="600519", name="大盘股",
                     pct=1.0, amount=3e9, turnover=1.0, per=20.0, pb=6.0,
                     mktcap=2e8),
              _stock(symbol="sz000002", code="000002", name="ST坏股",
                     pct=9.9)]
    sectors = {"new_blhy": {"kind": "industry", "name": "电子信息",
                            "pct": 3.54, "leader": "创意信息",
                            "leader_pct": 20.0},
               "gn_test": {"kind": "concept", "name": "测试概念",
                           "pct": 5.0, "leader": "测试股",
                           "leader_pct": 10.0}}
    data = ai.build_picks(stocks, sectors)
    assert data["stock_count"] == 3
    assert data["short"][0]["code"] == "000001"
    assert all(p["name"] != "ST坏股" for p in data["short"])
    assert data["long"] and data["long"][0]["knowledge"]
    assert any(k["id"] == "person-04"
               for k in data["long"][0]["knowledge"])
    assert any(k["id"] == "ashare-01"
               for k in data["short"][0]["knowledge"])
    assert data["sector_strength"]["industry"][0]["name"] == "电子信息"
    assert "非投资建议" in data["disclaimer"]
    # No fusion inputs: news/institution missing (0), volume from snapshot.
    top = data["short"][0]
    assert top["breakdown"]["market"]["score"] == 34.0
    assert top["breakdown"]["news"] == {"score": 0.0, "missing": True,
                                        "evidence": []}
    assert top["breakdown"]["institution"]["missing"] is True
    # No same-time baseline: entry shape scores 0, labelled missing.
    assert top["breakdown"]["volume"]["score"] == 0.0
    assert top["breakdown"]["volume"]["missing"] is True
    assert top["score"] == 34.0
    assert data["weights"]["news"]["rumor_total_cap"] == 0.0  # PR3 传闻不加分
    assert data["source_status"]["news"]["ok"] is False


def _news(text, credibility="official", score=8, code="000001",
          time="2026-12-03 00:30:00", source="announcement"):
    return {"source": source, "credibility": credibility, "time": time,
            "text": text, "score": score,
            "stocks": [{"symbol": code, "name": "测试股"}] if code else []}


def test_news_fusion_credibility_rumor_clarification():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    now = datetime(2026, 12, 3, 1, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
    stocks = [_stock()]
    items = [
        _news("测试股拟回购股份"),                       # official 8*.5*1=4
        _news("测试股互动易回复订单良好", credibility="company",
              source="irm"),                            # 8*.5*.9=3.6
        _news("传闻测试股获大单", credibility="rumor_unverified",
              score=20, source="rumor"),                # capped, rumor<=2
        _news("网传测试股重组", credibility="rumor_unverified",
              score=20, source="rumor"),
        _news("测试股发布澄清公告：不存在重大重组事项", score=0),
        _news("旧闻测试股回购", time="2026-12-01 00:30:00"),  # >24h 忽略
        _news("弱催化", score=3),                        # <4 忽略
    ]
    out = ai.news_scores(items, stocks, now=now)
    slot = out["000001"]
    # 边际递减: 4 + 3.6*0.6 + 传闻0 - 澄清6 = 0.16
    assert slot["score"] == 0.2
    # 已带关联代码的公告不按名称误配给文中提及的其他公司
    sponsor = _news("甲公司:测试股股份有限公司出具核查意见", code="688432")
    assert "000001" not in ai.news_scores([sponsor], stocks, now=now)
    labels = [e["label"] for e in slot["evidence"]]
    assert "澄清否认" in labels and "传闻未证实" in labels


def test_institution_fusion_and_volume_exit():
    maps = {"trade_date": "2026-12-02",
            "institution": {"000001": {"net_yi": 2.0, "seats": 3}},
            "connect": {"000001": {"net_yi": 1.0, "seats": 1}},
            "block": {"000001": {"discount_pct": 12.0, "amount_yi": 0.5}},
            "errors": {}}
    score, evidence = ai.institution_score("000001", maps)
    assert score == 2.0 * 3 + 1.0 * 2 - 4.0  # 机构+股通-大宗折价罚
    assert {e["kind"] for e in evidence} == {
        "institution", "connect", "block_trade"}
    sell_maps = {"trade_date": "2026-12-02",
                 "institution": {"000001": {"net_yi": -3.0, "seats": 2}},
                 "connect": {}, "block": {}, "errors": {}}
    assert ai.institution_score("000001", sell_maps)[0] == -9.0
    # 量价撤离: 长上影放量
    exit_stock = _stock(pct=6.0, price=10.2, high=10.8, amount=3e8)
    vm = ai.volume_score_map([exit_stock])
    assert vm["000001"]["score"] == -7.0
    assert "撤离" in vm["000001"]["evidence"][0]["signal"]


def test_build_picks_fusion_total_and_missing_source():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    now = datetime(2026, 12, 3, 1, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
    maps = {"trade_date": "2026-12-02",
            "institution": {"000001": {"net_yi": -2.0, "seats": 2}},
            "connect": {}, "block": {}, "errors": {}}
    data = ai.build_picks(
        [_stock()], {}, news_items=[_news("测试股拟回购股份")],
        capital_maps=maps,
        source_status={"news": {"ok": True, "count": 1, "errors": {}},
                       "institution": {"ok": True, "errors": {}},
                       "volume": {"ok": True, "errors": {}}},
        now=now)
    top = data["short"][0]
    b = top["breakdown"]
    assert b["market"]["score"] == 34.0
    assert b["news"]["score"] == 4.0 and b["news"]["evidence"]
    assert b["institution"]["score"] == -6.0  # 机构净卖降分
    assert b["volume"]["score"] == 0.0  # 无基线不加进场分
    assert top["score"] == 34.0 + 4.0 - 6.0
    assert b["volume"]["missing"] is True
    # 新闻源失败只缺新闻部分，整榜照常
    data2 = ai.build_picks([_stock()], {}, news_items=None,
                           capital_maps=maps, now=now)
    assert data2["short"][0]["breakdown"]["news"]["missing"] is True
    assert data2["short"][0]["score"] == 34.0 - 6.0


def test_picks_api(monkeypatch):
    fake = ai.build_picks([_stock()], {})
    fake.update(updated_at="2026-12-03T01:00:00+08:00", stale=False)
    monkeypatch.setattr(main.ai, "get_picks", lambda force=False: fake)
    with TestClient(main.app) as client:
        r = client.get("/api/v1/analysis/picks")
        assert r.status_code == 200
        body = r.json()
        assert body["short"][0]["score"] == 34.0  # 行情34，无基线量价0
        assert body["short"][0]["breakdown"]["market"]["score"] == 34.0
        assert body["weights"]["institution"]["net_yi_multiplier"] == 3.0
        assert body["source_status"]["volume"]["ok"] is True
        assert body["long"][0]["reasons"]
        assert "不自动下单" in body["disclaimer"]
        assert "非投资建议" in body["disclaimer"]


def test_long_penalty_floor_and_by_code_reuse(monkeypatch):
    # Regression: heavy long-risk penalty (38) over a weak long
    # score (~19.8) must floor at 0.0, not go negative; the
    # valuation coordinate must reuse one by_code dict per loop.
    from app.services import valuation
    captured = []

    def fake_median(code, stocks, board_map):
        captured.append(stocks)  # keep refs so identity is real
        return {"status": "ok", "code": code}

    monkeypatch.setattr(valuation, "industry_median", fake_median)
    weak = {"price": 10.0, "pct": -1.0, "amount": 1e6, "high": 10.2,
            "low": 9.8, "open": 10.0, "prev_close": 10.1,
            "turnover": 0.1, "per": 50.0, "pb": 7.0, "mktcap": 3e6,
            "nmc": 2e6}
    stocks = [_stock(code="000001", symbol="sz000001", **weak),
              _stock(code="000002", symbol="sz000002", **weak)]
    fin = {"deducted_profit": 1e8, "net_profit": 1e8, "ocf": -1e8,
           "goodwill_ratio_pct": 40, "debt_ratio_pct": 90,
           "deducted_growth_pct": -40}
    data = ai.build_picks(
        stocks, {},
        financial_summaries={"000001": fin, "000002": fin},
        board_map={"000001": {"board_name": "银行"},
                   "000002": {"board_name": "银行"}})
    assert [p["score"] for p in data["long"]] == [0.0, 0.0]
    assert all(p["valuation_coordinate"]["status"] == "ok"
               for p in data["long"])
    assert len(captured) == 2
    assert captured[0] is captured[1]
    assert set(captured[0]) == {"000001", "000002"}
