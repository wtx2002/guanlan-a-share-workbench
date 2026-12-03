"""财报核查规则层测试 (pure, no network)."""
from app.services import financial as fin


def _main(**kw):
    base = {"TOTALOPERATEREVE": 6.13e9, "TOTALOPERATEREVETZ": 80.3,
            "PARENTNETPROFIT": 1.19e9, "PARENTNETPROFITTZ": 275.6,
            "KCFJCXSYJLR": 1.16e9, "KCFJCXSYJLRTZ": 282.5,
            "ROEJQ": 22.59, "XSMLL": 34.26, "XSJLL": 19.41,
            "ZCFZL": 47.61, "REPORT_DATE_NAME": "2026三季报"}
    base.update(kw)
    return base


def _rows():
    main = [_main(),
            _main(XSMLL=32.23, XSJLL=15.50, REPORT_DATE_NAME="2026中报"),
            _main(XSMLL=30.52, XSJLL=14.81, REPORT_DATE_NAME="2026一季报"),
            _main(XSMLL=25.14, XSJLL=9.56, REPORT_DATE_NAME="2025年报"),
            _main(ROEJQ=8.45, REPORT_DATE_NAME="2025三季报")]
    cash = [{"NETCASH_OPERATE": 1.166e9, "CONSTRUCT_LONG_ASSET": 1.888e9}]
    balance = [{"ACCOUNTS_RECE": 2.55e9, "INVENTORY": 1.93e9}] + \
              [{}] * 3 + [{"ACCOUNTS_RECE": 1.23e9, "INVENTORY": 0.79e9}]
    return main, cash, balance


def test_fangzheng_like_checks():
    main, cash, balance = _rows()
    checks = {c["name"]: c for c in fin.build_checks(
        main, cash, balance, quote={"per": 34.0, "pb": 5.56})}
    assert checks["营收增长"]["label"] == "健康"
    assert checks["扣非净利润"]["label"] == "健康"
    assert "11.6" in checks["扣非净利润"]["detail"]
    assert checks["现金流含金量"]["label"] == "健康"  # 11.66/11.89≈0.98
    fcf = checks["资本开支与自由现金流"]
    assert fcf["label"] == "关注" and "-7.22" in fcf["detail"]
    assert checks["毛利率趋势"]["label"] == "健康"
    assert checks["ROE（累计口径）"]["label"] == "健康"
    assert checks["资产负债率"]["label"] == "健康"
    # 应收同比+107% vs 营收+80% -> 差27pp 关注; 存货+145% -> 异常
    assert checks["应收账款增速"]["label"] == "关注"
    assert checks["存货增速"]["label"] == "异常"
    assert checks["估值PE/PB/PEG"]["kb"] == "fundamental-05"
    assert all(c["kb"].startswith("fundamental-") for c in checks.values())


def test_weak_cashflow_and_negative_growth():
    main, cash, balance = _rows()
    main[0] = _main(TOTALOPERATEREVETZ=-5.0, KCFJCXSYJLRTZ=-30.0,
                    KCFJCXSYJLR=5e8, ZCFZL=78.0)
    cash = [{"NETCASH_OPERATE": 2e8, "CONSTRUCT_LONG_ASSET": 9e8}]
    checks = {c["name"]: c for c in fin.build_checks(main, cash, balance)}
    assert checks["营收增长"]["label"] == "异常"
    assert checks["现金流含金量"]["label"] == "异常"  # 0.17
    assert checks["资产负债率"]["label"] == "异常"
    assert checks["扣非净利润"]["label"] == "异常"


def test_missing_sources_labelled_not_fabricated():
    main, _, _ = _rows()
    checks = {c["name"]: c for c in fin.build_checks(main, [], [])}
    assert checks["现金流含金量"]["label"] == "无数据"
    assert checks["应收账款增速"]["label"] == "无数据"
    assert "估值PE/PB/PEG" not in checks  # no quote -> no valuation check
