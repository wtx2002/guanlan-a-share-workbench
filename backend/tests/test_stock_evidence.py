"""股东户数 / 券商研报 / 东财质押解禁 / 解禁比例口径 tests."""
import os
import sys
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["GUANLAN_NO_COLLECT"] = "1"

from app.services import datacenter, event_calendar
from app.services import risk_factors as rf
from app.services import stock_evidence as se


def setup_function():
    se.reset_caches_for_tests()
    event_calendar._cache.clear()


def test_holder_latest_previous_and_cache():
    calls = []

    def fetcher(report, filt):
        calls.append((report, filt))
        assert report == "RPT_HOLDERNUM_DET"
        assert filt == '(SECUCODE="600519.SH")'
        return ([
            {"END_DATE": "2026-09-30", "NOTICE_DATE": "2026-10-25",
             "HOLDER_NUM": 90000},
            {"END_DATE": "2026-06-30", "NOTICE_DATE": "2026-08-20",
             "HOLDER_NUM": 100000},
        ], 2)

    out = se.get_holder("600519", fetcher=fetcher)
    assert out["status"] == "ok" and out["cached"] is False
    assert out["latest"]["report_date"] == "2026-09-30"
    assert out["previous"]["report_date"] == "2026-06-30"
    assert out["change"] == -10000 and out["change_pct"] == -10.0
    assert "披露间隔不固定" in out["note"]
    assert "不进评分" in out["note"]
    again = se.get_holder("600519", fetcher=fetcher)
    assert again["cached"] is True and len(calls) == 1


def test_holder_fallback_latest_table_labelled():
    def fetcher(report, filt):
        if report == "RPT_HOLDERNUM_DET":
            return [], 0
        return ([{"END_DATE": "2026-09-30", "HOLDER_NUM": 90000,
                  "PRE_HOLDER_NUM": 95000}], 1)

    out = se.get_holder("000001", fetcher=fetcher)
    assert "回退" in out["source"]
    assert out["previous"]["holder_num"] == 95000
    assert out["previous"]["report_date"] is None


def test_holder_failure_is_missing_not_fabricated():
    def boom(report, filt):
        raise RuntimeError("down")

    out = se.get_holder("600519", fetcher=boom)
    assert out["status"] == "source_down"
    assert out["latest"] is None and "空缺" in out["note"]


def test_broker_reports_params_parse_and_cache():
    urls = []

    def fetcher(url):
        urls.append(url)
        return {"hits": 25, "data": [{
            "publishDate": "2026-12-01 00:00:00",
            "orgSName": "某证券", "emRatingName": "买入",
            "title": "测试研报", "predictThisYearEps": 1.2,
            "predictNextYearEps": 1.5,
            "predictNextTwoYearEps": None}]}

    out = se.get_broker_reports(
        "600519", fetcher=fetcher, today=date(2026, 12, 8))
    assert "code=600519" in urls[0] and "qType=0" in urls[0]
    assert "beginTime=2024-12-08" in urls[0]
    assert "endTime=2026-12-08" in urls[0]
    assert out["total"] == 25 and out["shown"] == 1
    assert out["items"][0]["org_name"] == "某证券"
    assert out["items"][0]["rating"] == "买入"
    assert out["items"][0]["forecast_eps"]["this_year"] == 1.2
    assert "机构观点，不是事实" in out["note"]
    assert "其余24条没显示" in out["note"]
    again = se.get_broker_reports(
        "600519", fetcher=fetcher, today=date(2026, 12, 8))
    assert again["cached"] is True and len(urls) == 1


def test_broker_reports_failure_is_missing():
    out = se.get_broker_reports(
        "600519",
        fetcher=lambda url: (_ for _ in ()).throw(
            RuntimeError("down")),
        today=date(2026, 12, 8))
    assert out["status"] == "source_down"
    assert out["items"] == [] and "空缺" in out["note"]


def test_datacenter_empty_code_9201_is_not_failure(monkeypatch):
    from app import http_client
    monkeypatch.setattr(
        http_client, "get_text",
        lambda *a, **k: '{"success": false, "code": 9201,'
                        ' "message": "返回数据为空"}')
    rows, total = datacenter.fetch_report("RPT_LIFT_STAGE", "(x)")
    assert rows == [] and total == 0


def test_eastmoney_pledge_unlock_and_empty_unlock():
    calls = []

    def fetcher(report, filt, sort, sort_type, page_size):
        calls.append(report)
        if report == "RPT_CSDC_LIST":
            assert '(SECURITY_CODE="600519")' in filt
            return ([{"TRADE_DATE": "2026-12-04",
                      "PLEDGE_RATIO": 12.5}], 1)
        assert report == "RPT_LIFT_STAGE"
        return ([{"FREE_DATE": "2026-12-20", "FREE_RATIO": 0.12,
                  "TOTAL_RATIO": 0.05,
                  "FREE_SHARES_TYPE": "首发原股东"}], 1)

    provider = rf.EastmoneyRiskFactorProvider(
        fetcher=fetcher, today=lambda: date(2026, 12, 8))
    factors = provider.get_risk_factors("600519")
    assert calls == ["RPT_CSDC_LIST", "RPT_LIFT_STAGE"]  # serial
    assert factors["pledge_ratio"] == 12.5
    assert factors["pledge_as_of"] == "2026-12-04"
    assert factors["unlock_30d_ratio"] == 5.0       # 占总股本
    assert factors["unlock_30d_free_ratio"] == 12.0  # 占流通股
    assert factors["rd_capitalization_ratio"] is None
    check = rf.risk_factor_check("600519", provider=provider)
    assert "全公司质押比例12.5%" in check["detail"]
    assert "不是控股股东质押比例" in check["detail"]
    assert "占总股本5.00%、占流通股12.00%" in check["detail"]
    # cached: no refetch within 24h
    again = provider.get_risk_factors("600519")
    assert again["cached"] is True and len(calls) == 2

    def empty_unlock(report, filt, sort, sort_type, page_size):
        if report == "RPT_CSDC_LIST":
            return [], 0
        return [], 0  # 9201 already mapped to empty upstream

    provider2 = rf.EastmoneyRiskFactorProvider(
        fetcher=empty_unlock, today=lambda: date(2026, 12, 8))
    factors2 = provider2.get_risk_factors("600519")
    assert factors2["pledge_ratio"] is None  # empty != 0
    assert factors2["unlock_30d_ratio"] == 0.0  # real no-unlock


def test_event_calendar_unlock_ratio_basis(monkeypatch):
    def fake_fetch_all(report, filt="", **kw):
        if report == "RPT_LIFT_STAGE":
            return ([{"SECURITY_CODE": "000001",
                      "SECURITY_NAME_ABBR": "测试股",
                      "FREE_DATE": "2026-12-10 00:00:00",
                      "LIFT_MARKET_CAP": 600000, "FREE_RATIO": 0.12,
                      "TOTAL_RATIO": 0.05,
                      "CURRENT_FREE_SHARES": 10000,
                      "FREE_SHARES_TYPE": "首发原股东"}], 1)
        raise RuntimeError("down")

    monkeypatch.setattr(event_calendar.datacenter, "fetch_all",
                        fake_fetch_all)
    monkeypatch.setattr(
        event_calendar.datacenter, "fetch_report",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
    out = event_calendar.fetch_calendar(
        days=30, codes=["000001"], today=date(2026, 12, 7))
    title = out["events"][0]["title"]
    assert "占流通股12.0%" in title
    assert "占总股本5.0%" in title
    assert "占总股本12.0%" not in title
