"""终版人设增补（2026-12-04）: 双剧本/红黄线/降级锁/大白话四行."""
from app.services import analysis_card as card_svc
from app.services import financial as fin
from app.services import llm_report


def _main_row(year, period, np_=1e9):
    return {"TOTALOPERATEREVE": 5e9, "TOTALOPERATEREVETZ": 10.0,
            "PARENTNETPROFIT": np_, "PARENTNETPROFITTZ": 5.0,
            "KCFJCXSYJLR": np_, "KCFJCXSYJLRTZ": 5.0,
            "ROEJQ": 10.0, "XSMLL": 30.0, "XSJLL": 15.0,
            "ZCFZL": 40.0, "REPORT_DATE_NAME": f"{year}{period}",
            "SECURITY_NAME_ABBR": "测试股份"}


def _rows(goodwill=0.0, ocf_annual=1e9):
    main = [_main_row(2026, "三季报")]
    cash = [{"NETCASH_OPERATE": 8e8, "CONSTRUCT_LONG_ASSET": 1e8,
             "REPORT_DATE_NAME": "2026三季报"}]
    for year in (2025, 2024, 2023):
        main.append(_main_row(year, "年报"))
        cash.append({"NETCASH_OPERATE": ocf_annual,
                     "CONSTRUCT_LONG_ASSET": 1e8,
                     "REPORT_DATE_NAME": f"{year}年报"})
    balance = [{"ACCOUNTS_RECE": 1e9, "INVENTORY": 1e9,
                "REPORT_DATE_NAME": "2026三季报",
                "GOODWILL": goodwill, "TOTAL_PARENT_EQUITY": 1e10,
                "TOTAL_ASSETS": 2e10, "MONETARYFUNDS": 2e9,
                "SHORT_LOAN": 1e9, "LONG_LOAN": 1e9,
                "BOND_PAYABLE": None, "SHORT_BOND_PAYABLE": None}]
    return main, cash, balance


def _checks(**kw):
    main, cash, balance = _rows(**kw)
    return {c["name"]: c for c in fin.build_checks(main, cash, balance)}


def test_goodwill_red_yellow_lines():
    assert _checks(goodwill=6e9)["商誉/净资产（红黄线）"]["label"] == "异常"
    assert _checks(goodwill=4e9)["商誉/净资产（红黄线）"]["label"] == "关注"
    assert _checks(goodwill=1e9)["商誉/净资产（红黄线）"]["label"] == "健康"


def test_three_year_cashflow_cover_lines():
    key = "近3年现金流覆盖（红黄线）"
    assert _checks(ocf_annual=4e8)[key]["label"] == "异常"   # 0.4 红线
    assert _checks(ocf_annual=6e8)[key]["label"] == "关注"   # 0.6 黄线
    assert _checks(ocf_annual=1e9)[key]["label"] == "健康"   # 1.0


def test_pledge_unlock_missing_labelled():
    check = _checks()["质押/解禁/研发资本化（红黄线）"]
    assert check["label"] == "无数据" and "无股票代码" in check["detail"]


def _quote(pct=1.0):
    return {"symbol": "sz000001", "code": "000001", "name": "测试股份",
            "price": 10.0, "pct": pct, "amount": 5e8,
            "high": 10.5, "low": 9.8, "per": 15.0, "pb": 1.5}


def test_downgrade_lock_caps_posture_without_financials():
    card = card_svc.build_card(_quote(pct=4.0), financial=None,
                               trend={"status": "ok", "kind": "x",
                                      "label": "趋势", "score_delta": 20,
                                      "text": "走势", "judgment": "强"})
    assert "数据缺失降级锁" in card["verdict"]
    assert "纳入观察" in card["verdict"]
    assert "右侧趋势跟随待确认" not in card["verdict"]


def test_red_line_veto_and_script_routing():
    main, cash, balance = _rows(goodwill=6e9)
    financial = {"checks": fin.build_checks(main, cash, balance),
                 "report_period": "2026三季报"}
    card = card_svc.build_card(_quote(pct=8.0), financial=financial)
    assert card["verdict"].startswith("彻底回避")
    assert card["script"]["code"] == "B"
    calm = card_svc.build_card(_quote(pct=0.5), financial=financial)
    assert calm["script"]["code"] == "A"


def test_plain_summary_four_lines():
    card = card_svc.build_card(_quote())
    lines = card["plain_summary"].splitlines()
    assert len(lines) == 4
    assert lines[0].startswith("当前姿态：")
    assert lines[1].startswith("盯盘锚点：")
    assert lines[2].startswith("离场红线：")
    assert lines[3].startswith("仓位纪律：")


def test_llm_prompt_carries_final_persona():
    prompt = llm_report.SYSTEM_PROMPT
    for needle in ("双剧本路由", "剧本A", "剧本B", "红线一票否决",
                   "商誉/净资产>50%", "数据缺失降级锁",
                   "当前姿态/盯盘锚点/离场红线/仓位纪律",
                   "传闻必须标注未证实", "澄清否认不作利好"):
        assert needle in prompt
