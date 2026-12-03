"""2026-12-03 deep-diagnosis Phase 0/1 regression tests."""
from app.services import trading_calendar as tc
from app.services.anomaly import (calc_limit_prices, detect, is_limit_up,
                                  limit_pct, limit_ratio_pct)
from app.services.backtest import run_backtest
from app.services.capital import aggregate_institutions
from app.services.evidence import story_key
from app.services.financial import build_checks, is_financial_sector
from app.services.market import MarketState
from app.services.symbols import (code_to_symbol, is_index_symbol,
                                  linked_stock_codes,
                                  normalize_ashare_symbol)
from app.sources import news as news_src


def test_calendar_2027_extension():
    assert tc.coverage_bounds()[1] == "2027-12-31"
    assert not tc.is_trading_day("2027-01-01")
    assert tc.is_trading_day("2027-01-04")
    assert not tc.is_trading_day("2027-02-05")
    assert not tc.is_trading_day("2027-10-01")
    assert tc.is_trading_day("2027-10-08")
    assert len(tc.trading_days_after("2026-12-04", 20)) == 20


def test_symbol_normalize_920_and_index_isolation():
    assert code_to_symbol("920001") == "bj920001"
    assert normalize_ashare_symbol("920001") == "bj920001"
    assert normalize_ashare_symbol("600519") == "sh600519"
    assert is_index_symbol("sh000001")
    assert normalize_ashare_symbol("sh000001") == ""
    item = {"stocks": [{"symbol": "sh000001"}, {"symbol": "sz000001"}]}
    assert linked_stock_codes(item) == {"000001"}
    assert linked_stock_codes({"stocks": [{"symbol": "sh000001"}]}) == set()


def test_summary_not_polluted_by_single_search():
    st = MarketState()
    st.summary_override = {"stock_count": 5581, "up": 3000}
    st.stocks["002421"] = {"code": "002421", "name": "达实智能",
                           "price": 2.83, "pct": 1.0, "amount": 1e8}
    assert st.summary()["stock_count"] == 5581


def test_media_label_scores_in_card():
    from app.services.analysis_card import build_card
    quote = {"symbol": "sz002439", "code": "002439", "name": "启明星辰",
             "price": 15.66, "pct": 6.46, "amount": 2e9, "high": 15.98,
             "low": 14.31, "prev_close": 14.71}
    news = [{"text": "公司获重大合同订单", "score": 6,
             "credibility": "media", "source": "sina",
             "time": "2026-12-03 10:00:00", "stocks": []}]
    card = build_card(quote, news=news)
    assert card["sections"]["news"][0]["label"] == "利好催化"
    assert card["score"] >= 2


def test_clarification_exempt_from_min_score(monkeypatch):
    item = {"source": "announcement", "credibility": "official",
            "id": "x1", "time": "2026-12-03 10:00:00",
            "text": "公司澄清：不存在相关合作，未涉及该业务",
            "stocks": [{"symbol": "sz002439", "name": "启明星辰"}]}
    monkeypatch.setattr(news_src, "_sources",
                        lambda: (("announcement", lambda: [dict(item)]),))
    out, errors = news_src.fetch_all_news(min_score=4)
    assert len(out) == 1 and not errors


def test_limit_rules_precise():
    assert limit_ratio_pct("300001", "ST特锐德") == 20.0
    assert limit_ratio_pct("688001", "ST华兴") == 20.0
    assert limit_ratio_pct("600001", "ST测试") == 5.0
    assert limit_ratio_pct("920001", "北交股") == 30.0
    assert limit_ratio_pct("001001", "N新股") is None
    assert limit_pct("001001", "N新股") == float("inf")
    up, down = calc_limit_prices(10.05, "600000", "浦发银行")
    assert (up, down) == (11.06, 9.05)
    assert not is_limit_up({"code": "600000", "name": "浦发银行",
                            "price": 10.95, "prev_close": 10.05,
                            "pct": 9.0})
    assert is_limit_up({"code": "600000", "name": "浦发银行",
                        "price": 11.06, "prev_close": 10.05,
                        "pct": 10.05})


def _stock(code, name, price, pct, prev_close, amount=2e8):
    return {"code": code, "symbol": "sz" + code, "name": name,
            "price": price, "pct": pct, "prev_close": prev_close,
            "amount": amount, "high": price}


def test_detect_no_false_seal_and_nc_exempt():
    prev = {"600000": _stock("600000", "浦发银行", 10.5, 4.5, 10.05),
            "001001": _stock("001001", "N新股", 20.0, 30.0, 15.0)}
    curr = {"600000": _stock("600000", "浦发银行", 10.95, 9.0, 10.05),
            "001001": _stock("001001", "N新股", 24.0, 60.0, 15.0)}
    events, _ = detect(prev, curr, {}, {}, {}, 100000)
    assert not [e for e in events if e["kind"] == "new_limit_up"]


def _bars_with_split():
    bars = []
    for i in range(70):
        split = i >= 65
        raw = 10.0 if split else 20.0
        bars.append({"date": f"2026-{(i // 28) + 1:02d}-{(i % 28) + 1:02d}",
                     "open": raw, "close": 10.0, "high": raw, "low": raw,
                     "volume": 1000000, "raw_open": raw,
                     "raw_close": raw, "adjusted": True})
    for i in range(55, 65):
        bars[i]["close"] = 10.0 + (i - 54) * 0.2
        bars[i]["raw_close"] = bars[i]["close"] * 2
        bars[i]["raw_open"] = bars[i]["raw_close"]
        bars[i]["open"] = bars[i]["close"]
        bars[i]["high"] = bars[i]["close"]
    bars[64]["close"] = 12.0
    bars[64]["raw_close"] = 24.0
    for i in range(65, 70):
        bars[i]["close"] = 12.0
        bars[i]["raw_close"] = 12.0
        bars[i]["raw_open"] = 12.0
    return bars


def test_backtest_split_no_fake_crash():
    result = run_backtest(_bars_with_split(), "volume_breakout",
                          symbol="sh600000")
    values = [e["equity"] for e in result["equity_curve"]]
    assert min(values) > 80000


def test_picks_basis_prefers_qfq_continuous():
    from app.services.picks_history import _basis_series
    by_date = {"2026-12-01": {"raw": 20.0, "adjusted": 10.0},
               "2026-12-08": {"raw": 10.0, "adjusted": 10.0}}
    prices, entries, bases, _ = _basis_series(
        by_date, "2026-12-01", ["2026-12-08"], 20.0)
    assert bases == ["qfq_adjusted"]
    assert prices[0] / entries[0] == 1.0


def _fin_rows(name="浦发银行"):
    main = [
        {"SECURITY_NAME_ABBR": name, "REPORT_DATE_NAME": "2026三季报",
         "REPORT_DATE": "2026-09-30", "TOTALOPERATEREVE": 1e11,
         "TOTALOPERATEREVETZ": 5.0, "PARENTNETPROFIT": 3e10,
         "PARENTNETPROFITTZ": 3.0, "KCFJCXSYJLR": 3e10,
         "KCFJCXSYJLRTZ": 3.0, "ROEJQ": 8.0, "XSMLL": None,
         "XSJLL": 30.0, "ZCFZL": 92.0},
        {"REPORT_DATE_NAME": "2025三季报", "REPORT_DATE": "2025-09-30",
         "ROEJQ": 7.5, "XSJLL": 28.0},
    ]
    cash = [{"REPORT_DATE_NAME": "2026三季报",
             "REPORT_DATE": "2026-09-30", "NETCASH_OPERATE": -5e10,
             "CONSTRUCT_LONG_ASSET": 1e9}]
    bal = [{"REPORT_DATE_NAME": "2026三季报",
            "REPORT_DATE": "2026-09-30", "ACCOUNTS_RECE": None,
            "INVENTORY": None}]
    return main, cash, bal


def test_financial_sector_routing_and_yoy():
    assert is_financial_sector("浦发银行")
    checks = build_checks(*_fin_rows())
    by_name = {c["name"]: c for c in checks}
    assert by_name["资产负债率"]["label"] != "异常"
    assert by_name["现金流含金量"]["label"] == "无数据"
    assert by_name["存货增速"]["label"] == "无数据"
    assert "同比+2.0个百分点" in by_name["净利率趋势"]["detail"]


def test_capital_filters_three_day_list():
    row = {"OPERATEDEPT_NAME": "机构专用", "SECURITY_CODE": "600000",
           "OPERATEDEPT_CODE": "1", "TRADE_ID": "a", "BUY": 1e8,
           "SELL": 0, "NET": 1e8, "EXPLANATION": "日涨幅偏离值达7%"}
    row3 = {**row, "TRADE_ID": "b",
            "EXPLANATION": "连续三个交易日涨幅偏离值累计达20%"}
    buy, _ = aggregate_institutions([row, row3], [], {})
    assert buy[0]["net_yi"] == 1.0


def test_story_key_keeps_companies_apart():
    base = "关于收到监管工作函的公告公司将积极配合核查并及时披露进展情况说明"
    a = {"text": "甲公司" + base, "stocks": [{"symbol": "sz000001"}]}
    b = {"text": "乙公司" + base, "stocks": [{"symbol": "sz000002"}]}
    assert story_key(a) != story_key(b)
    c = {"text": "【财联社12月3日电】甲公司" + base,
         "stocks": [{"symbol": "sz000001"}]}
    assert story_key(a) == story_key(c)


def test_llm_exemption_cannot_smuggle_claims():
    from app.services.llm_report import validate_llm_content
    card = {"evidence": [{"id": "f1", "kind": "quote",
                          "text": "现价15.66元"}]}
    ok, errors = validate_llm_content(
        "缺分位数据，仅供参考，公司已签99亿订单，建议重仓买入。", card)
    assert not ok and errors
    ok2, _ = validate_llm_content("缺分位数据，该项降级不判断。", card)
    assert ok2
