"""财报接线样本测试: checks/items 统一、个股卡读入、报告期对齐。

Pure samples, no network (get_financial_check's _fetch is faked).
Regression: financial returned checks/report_period while the card
read items/counts/reportName, so the card claimed 已核查 with an
empty list and no score/evidence from the financial checks.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["GUANLAN_NO_COLLECT"] = "1"

from app.services import analysis_card
from app.services import financial as fin

QUOTE = {"symbol": "sh600601", "code": "600601", "name": "样本股",
         "price": 10.0, "pct": 1.0, "amount": 5e9,
         "high": 10.6, "low": 9.8}
CANONICAL = {"name", "label", "detail", "status", "value", "kb",
             "report_period"}


def _main(**kw):
    base = {"SECURITY_NAME_ABBR": "样本股",
            "REPORT_DATE": "2026-09-30 00:00:00",
            "REPORT_DATE_NAME": "2026三季报",
            "NOTICE_DATE": "2026-10-28 00:00:00",
            "TOTALOPERATEREVE": 6.13e9, "TOTALOPERATEREVETZ": 80.3,
            "PARENTNETPROFIT": 1.19e9, "PARENTNETPROFITTZ": 275.6,
            "KCFJCXSYJLR": 1.16e9, "KCFJCXSYJLRTZ": 282.5,
            "ROEJQ": 22.59, "XSMLL": 34.26, "XSJLL": 19.41,
            "ZCFZL": 47.61}
    base.update(kw)
    return base


def _aligned_rows():
    main = [_main(),
            _main(XSMLL=32.23, XSJLL=15.50, REPORT_DATE="2026-06-30",
                  REPORT_DATE_NAME="2026中报"),
            _main(XSMLL=30.52, XSJLL=14.81, REPORT_DATE="2026-03-31",
                  REPORT_DATE_NAME="2026一季报"),
            _main(XSMLL=25.14, XSJLL=9.56, REPORT_DATE="2025-12-31",
                  REPORT_DATE_NAME="2025年报"),
            _main(ROEJQ=8.45, REPORT_DATE="2025-09-30",
                  REPORT_DATE_NAME="2025三季报")]
    cash = [{"REPORT_DATE": "2026-09-30", "REPORT_DATE_NAME": "2026三季报",
             "NETCASH_OPERATE": 1.166e9, "CONSTRUCT_LONG_ASSET": 1.888e9}]
    balance = [{"REPORT_DATE": "2026-09-30",
                "REPORT_DATE_NAME": "2026三季报",
                "ACCOUNTS_RECE": 2.55e9, "INVENTORY": 1.93e9},
               {}, {}, {},
               {"REPORT_DATE": "2025-09-30",
                "REPORT_DATE_NAME": "2025三季报",
                "ACCOUNTS_RECE": 1.23e9, "INVENTORY": 0.79e9}]
    return main, cash, balance


def test_eight_checks_enter_card_display_score_evidence():
    # Exactly the old get_financial_check shape: checks + report_period
    # only (no items/counts/reportName), entries without status/value.
    labels = ["健康"] * 5 + ["关注", "异常", "无数据"]
    financial = {
        "report_period": "2026三季报",
        "checks": [{"name": f"核查项{i + 1}", "label": label,
                    "detail": f"样本明细{i + 1}", "kb": "fundamental-01"}
                   for i, label in enumerate(labels)],
    }
    card = analysis_card.build_card(QUOTE, financial=financial)
    section = card["sections"]["financial"]
    assert section["status"] == "已核查"
    assert len(section["items"]) == 8
    assert section["checks"] == section["items"]
    assert all(CANONICAL <= set(i) for i in section["items"])
    assert all(i["report_period"] == "2026三季报"
               for i in section["items"])
    assert [i["status"] for i in section["items"]] == \
        ["ok"] * 5 + ["warn", "bad", "missing"]
    assert all(i["value"] == i["label"] for i in section["items"])
    assert section["counts"] == {"ok": 5, "warn": 1, "bad": 1,
                                  "missing": 1}
    assert section["report"] == section["reportName"] == \
        section["report_period"] == "2026三季报"
    # Score truly includes the checks: +5*2 -1*3 -1 = +6 vs no financial.
    bare = analysis_card.build_card(QUOTE)
    assert card["score"] == bare["score"] + 6
    # Evidence cites the period, counts and the bad item by name.
    fin_ev = [e for e in card["evidence"] if e["kind"] == "financial"]
    assert len(fin_ev) == 1
    assert "2026三季报" in fin_ev[0]["text"]
    assert "健康5/关注1/异常1/无数据1" in fin_ev[0]["text"]
    assert "核查项7=异常" in fin_ev[0]["text"]
    report = analysis_card.build_report(card)
    dim2 = report["sections"][1]["body"]
    assert f"[{fin_ev[0]['id']}]" in dim2
    assert "核查项7=异常" in dim2


def test_build_checks_aligned_all_enter_card():
    main, cash, balance = _aligned_rows()
    checks = fin.build_checks(main, cash, balance,
                              quote={"per": 34.0, "pb": 5.56})
    assert checks and all(CANONICAL <= set(c) for c in checks)
    assert all(c["report_period"] == "2026三季报" for c in checks)
    by_name = {c["name"]: c for c in checks}
    assert by_name["现金流含金量"]["label"] == "健康"
    assert by_name["应收账款增速"]["label"] == "关注"
    card = analysis_card.build_card(
        QUOTE, financial={"checks": checks,
                          "report_period": "2026三季报"})
    items = card["sections"]["financial"]["items"]
    assert len(items) == len(checks) and items
    assert [i["name"] for i in items] == [c["name"] for c in checks]
    counts = card["sections"]["financial"]["counts"]
    assert sum(counts.values()) == len(checks)


def test_cross_period_cashflow_not_healthy():
    main, _cash, balance = _aligned_rows()
    # 中报现金流 (huge, would look 健康) vs 三季报净利: must not count.
    cash = [{"REPORT_DATE": "2026-06-30", "REPORT_DATE_NAME": "2026中报",
             "NETCASH_OPERATE": 9.9e9, "CONSTRUCT_LONG_ASSET": 1e8}]
    checks = {c["name"]: c for c in fin.build_checks(main, cash, balance)}
    for name in ("现金流含金量", "资本开支与自由现金流"):
        assert checks[name]["label"] == "无数据"
        assert checks[name]["status"] == "missing"
        assert "口径不一致" in checks[name]["detail"]
        assert "2026中报" in checks[name]["detail"]
        assert "2026三季报" in checks[name]["detail"]


def test_cross_period_balance_not_healthy_and_date_only_alignment():
    main, cash, _balance = _aligned_rows()
    balance = [{"REPORT_DATE": "2026-06-30",
                "REPORT_DATE_NAME": "2026中报",
                "ACCOUNTS_RECE": 1.0e9, "INVENTORY": 1.0e9}] + [{}] * 3 + \
              [{"REPORT_DATE": "2025-06-30",
                "REPORT_DATE_NAME": "2025中报",
                "ACCOUNTS_RECE": 2.0e9, "INVENTORY": 2.0e9}]
    checks = {c["name"]: c for c in fin.build_checks(main, cash, balance)}
    for name in ("应收账款增速", "存货增速"):
        assert checks[name]["label"] == "无数据"
        assert "口径不一致" in checks[name]["detail"]
        assert "2026中报" in checks[name]["detail"]
    # Alignment by REPORT_DATE alone (no REPORT_DATE_NAME) still works.
    cash_by_date = [{"REPORT_DATE": "2026-09-30 00:00:00",
                     "NETCASH_OPERATE": 1.166e9,
                     "CONSTRUCT_LONG_ASSET": 1.888e9}]
    checks = {c["name"]: c
              for c in fin.build_checks(main, cash_by_date, [])}
    assert checks["现金流含金量"]["label"] == "健康"


def _fake_fetch_factory(cash_rows, calls):
    main, _cash, balance = _aligned_rows()
    rows = {"RPT_F10_FINANCE_MAINFINADATA": main,
            "RPT_F10_FINANCE_GCASHFLOW": cash_rows,
            "RPT_F10_FINANCE_GBALANCE": balance}

    def fake_fetch(report, code, columns, page_size=9):
        calls[report] = columns
        return rows[report]
    return fake_fetch


def test_get_financial_check_unified_fields_and_summary_alignment(
        monkeypatch):
    calls = {}
    aligned_cash = [{"REPORT_DATE": "2026-09-30",
                     "REPORT_DATE_NAME": "2026三季报",
                     "NETCASH_OPERATE": 1.166e9,
                     "CONSTRUCT_LONG_ASSET": 1.888e9}]
    monkeypatch.setattr(fin, "_fetch",
                        _fake_fetch_factory(aligned_cash, calls))
    fin._cache.clear()
    try:
        result = fin.get_financial_check("600601",
                                         quote={"per": 34.0, "pb": 5.56})
        assert result["checks"] == result["items"] and result["checks"]
        assert all(CANONICAL <= set(c) for c in result["checks"])
        assert sum(result["counts"].values()) == len(result["checks"])
        assert result["reportName"] == result["report_period"] == \
            result["report"] == "2026三季报"
        assert result["summary"]["operating_cashflow_yi"] == 11.66
        assert result["summary"]["capex_yi"] == 18.88
        # Fetch must request REPORT_DATE for cash/balance alignment.
        assert "REPORT_DATE" in calls["RPT_F10_FINANCE_GCASHFLOW"]
        assert "REPORT_DATE" in calls["RPT_F10_FINANCE_GBALANCE"]

        # Cross-period cash: summary values withheld, checks 无数据.
        cross_cash = [{"REPORT_DATE": "2026-06-30",
                       "REPORT_DATE_NAME": "2026中报",
                       "NETCASH_OPERATE": 9.9e9,
                       "CONSTRUCT_LONG_ASSET": 1e8}]
        monkeypatch.setattr(fin, "_fetch",
                            _fake_fetch_factory(cross_cash, calls))
        fin._cache.clear()
        result = fin.get_financial_check("600601")
        assert result["summary"]["operating_cashflow_yi"] is None
        assert result["summary"]["capex_yi"] is None
        by_name = {c["name"]: c for c in result["checks"]}
        assert by_name["现金流含金量"]["label"] == "无数据"
        assert "口径不一致" in by_name["现金流含金量"]["detail"]
        card = analysis_card.build_card(QUOTE, financial=result)
        assert len(card["sections"]["financial"]["items"]) == \
            len(result["checks"])
    finally:
        fin._cache.clear()


def test_legacy_items_input_compatible():
    financial = {"reportName": "样本报告",
                 "counts": {"ok": 3, "warn": 0, "bad": 1},
                 "items": [{"label": "经营现金流", "value": "健康",
                            "status": "ok"},
                           {"label": "应收账款", "value": "异常",
                            "status": "bad"}]}
    card = analysis_card.build_card(QUOTE, financial=financial)
    section = card["sections"]["financial"]
    assert section["status"] == "已核查"
    assert section["report_period"] == section["reportName"] == "样本报告"
    assert section["counts"]["ok"] == 3  # legacy counts preserved
    first, second = section["items"]
    assert (first["name"], first["label"], first["status"]) == \
        ("经营现金流", "健康", "ok")
    assert (second["name"], second["label"], second["status"]) == \
        ("应收账款", "异常", "bad")
    assert all(CANONICAL <= set(i) for i in section["items"])
    fin_ev = [e for e in card["evidence"] if e["kind"] == "financial"]
    assert "应收账款=异常" in fin_ev[0]["text"]


def test_empty_financial_never_claims_checked():
    card = analysis_card.build_card(
        QUOTE, financial={"checks": [], "report_period": "2026三季报"},
        financial_state="ok")
    section = card["sections"]["financial"]
    assert section["status"] != "已核查"
    assert section["items"] == [] and section["checks"] == []
    assert section["counts"] == {"ok": 0, "warn": 0, "bad": 0,
                                  "missing": 0}
