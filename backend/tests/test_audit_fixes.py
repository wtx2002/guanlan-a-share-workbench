"""Regression tests from the 2026-12-03 full audit."""
from datetime import datetime
from zoneinfo import ZoneInfo

from app.collector import in_collect_window, in_trading_window
from app.services import ai_analysis as ai
from app.services import backtest as bt
from app.services import financial as fin
from app.services.market import MarketState

TZ = ZoneInfo("Asia/Shanghai")


def test_trading_window_seconds_precision():
    assert in_trading_window(datetime(2026, 12, 3, 11, 30, 0, tzinfo=TZ))
    assert not in_trading_window(datetime(2026, 12, 3, 11, 30, 45, tzinfo=TZ))
    assert not in_trading_window(datetime(2026, 12, 3, 12, 0, tzinfo=TZ))
    assert in_trading_window(datetime(2026, 12, 3, 13, 0, 0, tzinfo=TZ))
    assert not in_trading_window(datetime(2026, 12, 5, 10, 0, tzinfo=TZ))  # Sat
    # Collect window: 2-minute post-close grace captures final ticks.
    assert in_collect_window(datetime(2026, 12, 3, 11, 31, 30, tzinfo=TZ))
    assert in_collect_window(datetime(2026, 12, 3, 15, 1, 30, tzinfo=TZ))
    assert not in_collect_window(datetime(2026, 12, 3, 11, 33, 0, tzinfo=TZ))
    assert not in_collect_window(datetime(2026, 12, 3, 12, 0, tzinfo=TZ))


def test_limit_up_count_board_aware():
    st = MarketState()
    st.stocks = {
        "600601": {"code": "600601", "name": "方正科技", "price": 9.85,
                   "pct": 10.06, "amount": 1e9},
        "300001": {"code": "300001", "name": "创业板股", "price": 10,
                   "pct": 10.0, "amount": 1e9},   # not limit-up on 20cm
        "688001": {"code": "688001", "name": "科创股", "price": 10,
                   "pct": 19.9, "amount": 1e9},
    }
    assert st.summary()["limit_up"] == 2


def test_short_score_chinext_not_limit_tier():
    base = {"code": "300001", "name": "创业板股", "pct": 10.0,
            "amount": 3e8, "turnover": 5, "price": 11, "high": 11}
    _, reasons, _ = ai.short_score(base)
    assert not any("涨停梯队" in r for r in reasons)
    base["pct"] = 19.9
    _, reasons, _ = ai.short_score(base)
    assert any("涨停梯队" in r for r in reasons)


def test_backtest_beijing_symbol_and_limit():
    assert bt.normalize_symbol("920001") == "bj920001"
    assert bt.normalize_symbol("600519") == "sh600519"
    assert bt.limit_ratio("sz300001") == 0.20
    assert bt.limit_ratio("bj920001") == 0.30


def test_financial_negative_deducted_not_healthy():
    main = [{"TOTALOPERATEREVE": 1e9, "TOTALOPERATEREVETZ": 10,
             "PARENTNETPROFIT": -5e7, "PARENTNETPROFITTZ": 50,
             "KCFJCXSYJLR": -7e7, "KCFJCXSYJLRTZ": 40,
             "ROEJQ": -1.8, "XSMLL": 20, "XSJLL": -5, "ZCFZL": 40,
             "REPORT_DATE_NAME": "2026三季报"}]
    checks = fin.build_checks(main, [], [], None)
    kf = next(c for c in checks if c["name"] == "扣非净利润")
    assert kf["label"] == "异常"
