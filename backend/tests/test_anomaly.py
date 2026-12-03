import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app.services.anomaly import detect, limit_pct


def stock(code="600000", price=10.0, pct=0.0, amount=0.0, high=10.0,
          name="测试股份"):
    return {"code": code, "symbol": "sh" + code, "name": name,
            "price": price, "pct": pct, "amount": amount, "high": high}


def test_limit_pct_boards():
    assert limit_pct("600000", "浦发银行") == 9.5
    assert limit_pct("300001", "特锐德") == 19.5
    assert limit_pct("688001", "华兴源创") == 19.5
    assert limit_pct("920001", "北交所股") == 29.5
    assert limit_pct("600001", "ST测试") == 4.5  # 5% ratio - 0.5


def test_surge_upward_only():
    prev = {"600000": stock(price=10.0, amount=1e8)}
    curr = {"600000": stock(price=10.4, pct=4.0, amount=2.5e8, high=10.4)}
    events, _ = detect(prev, curr, {}, {}, {}, 1000)
    assert [e["kind"] for e in events] == ["surge"]
    # Mirror-image plunge must NOT be reported.
    curr_down = {"600000": stock(price=9.6, pct=-4.0, amount=2.5e8)}
    events, _ = detect(prev, curr_down, {}, {}, {}, 1000)
    assert events == []


def test_new_limit_up_and_cooldown():
    prev = {"600000": stock(price=10.8, pct=8.0, amount=1e8, high=10.8)}
    curr = {"600000": stock(price=11.0, pct=10.0, amount=3e8, high=11.0)}
    events, alerts = detect(prev, curr, {}, {}, {}, 1000)
    assert [e["kind"] for e in events] == ["new_limit_up"]
    # Same event inside 15-minute cooldown is suppressed.
    events2, _ = detect(prev, curr, {}, {}, alerts, 1000 + 600)
    assert events2 == []
    events3, _ = detect(prev, curr, {}, {}, alerts, 1000 + 901)
    assert len(events3) == 1


def test_uptrend_requires_near_high():
    prev = {"600000": stock(price=10.5, pct=5.0, amount=1e8, high=10.6)}
    curr = {"600000": stock(price=10.6, pct=6.0, amount=1.6e8, high=10.6)}
    events, _ = detect(prev, curr, {}, {}, {}, 1000)
    assert [e["kind"] for e in events] == ["uptrend"]
    curr_off_high = {"600000": stock(price=10.6, pct=6.0, amount=1.6e8,
                                     high=11.5)}
    events, _ = detect(prev, curr_off_high, {}, {}, {}, 1000)
    assert events == []


def test_sector_surge_thresholds():
    prev = {"new_a": {"code": "new_a", "kind": "industry", "name": "行业A",
                      "pct": 1.0, "amount": 1e10, "leader": "龙头",
                      "leader_pct": 5.0},
            "gn_b": {"code": "gn_b", "kind": "concept", "name": "概念B",
                     "pct": 1.0, "amount": 1e10, "leader": "龙头",
                     "leader_pct": 5.0}}
    curr = {"new_a": {**prev["new_a"], "pct": 1.9},
            "gn_b": {**prev["gn_b"], "pct": 1.9}}
    events, _ = detect({}, {}, prev, curr, {}, 1000)
    # Industry +0.9pp passes 0.8; concept +0.9pp fails 1.2.
    assert [e["code"] for e in events] == ["new_a"]


def test_sector_surge_requires_positive_day_pct():
    # 2026-12-03 实测: 陶瓷行业 -3.60% 单分钟收窄0.98pp 被误标板块急涨.
    prev = {"new_tchy": {"code": "new_tchy", "kind": "industry",
                         "name": "陶瓷行业", "pct": -4.58, "amount": 1e9,
                         "leader": "开尔新材", "leader_pct": 0.35}}
    curr = {"new_tchy": {**prev["new_tchy"], "pct": -3.60}}
    events, _ = detect({}, {}, prev, curr, {}, 1000)
    assert events == []
