"""2026-12-03 measured fixes: 东财H5资金流接入, 腾讯成交量单位
归一 (688/689股 vs 其余手), 系统代理默认禁用 + GUANLAN_USE_PROXY
开关. All fixtures, no network."""
import json
import os
import sys
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["GUANLAN_NO_COLLECT"] = "1"
os.environ["GUANLAN_DB"] = os.path.join(
    os.path.dirname(__file__), "test_guanlan.db")

import pytest  # noqa: E402

from app import http_client  # noqa: E402
from app.services import backtest as bt  # noqa: E402
from app.services import capital as cap  # noqa: E402
from app.services import fund_flow as ff  # noqa: E402


def _row(code, main, name="测试股"):
    return {"f12": code, "f14": name, "f2": 10.0, "f3": 1.5,
            "f62": main, "f184": 12.3, "f66": main * 0.7,
            "f72": main * 0.3, "f78": -main * 0.4, "f84": -main * 0.6}


def _payload(total, rows):
    return {"data": {"total": total, "diff": rows}}


@pytest.fixture(autouse=True)
def _reset():
    ff.reset_cache_for_tests()
    yield
    ff.reset_cache_for_tests()
    http_client.close_client()


# ---- fund flow parsing / paging ----

def test_parse_page_fields_and_dash():
    total, rows = ff.parse_page(_payload(5566, [
        _row("002131", 1269275360.0, "利欧股份"),
        {"f12": "000001", "f14": "平安银行", "f2": "-", "f3": "-",
         "f62": "-", "f184": "-", "f66": "-", "f72": "-",
         "f78": "-", "f84": "-"},
        {"f14": "无代码"}]))
    assert total == 5566 and len(rows) == 2
    r = rows[0]
    assert r["main_net"] == 1269275360.0 and r["main_net_yi"] == 12.69
    assert r["main_pct"] == 12.3 and r["super_large_yi"] == 8.88
    assert rows[1]["main_net"] is None  # '-' never faked as 0


def test_parse_page_dict_diff():
    payload = {"data": {"total": 2, "diff": {
        "0": _row("600601", 5e8), "1": _row("000001", -3e8)}}}
    total, rows = ff.parse_page(payload)
    assert total == 2 and [r["code"] for r in rows] == ["600601", "000001"]


def test_fetch_all_pagination_tops_and_map():
    pages = {
        1: _payload(5, [_row("600601", 5e8), _row("000001", -3e8)]),
        2: _payload(5, [_row("688146", 9e8), _row("002439", 1e8)]),
        3: _payload(5, [_row("000525", -8e8), _row("600601", 5e8)]),
    }
    seen = []

    def fetcher(pn, pz):
        seen.append(pn)
        return pages[pn]

    data = ff.fetch_all(fetcher=fetcher, page_size=2, top=2)
    assert sorted(seen) == [1, 2, 3]
    assert data["total"] == 5 and data["fetched"] == 5  # deduped
    assert data["complete"] is True and data["stale"] is False
    assert [r["code"] for r in data["main_inflow_top"]] == \
        ["688146", "600601"]
    assert [r["code"] for r in data["main_outflow_top"]] == \
        ["000525", "000001"]
    assert data["by_code"]["688146"]["main_net_yi"] == 9.0
    assert "东方财富资金流向" in data["source"] and "非真实账户" in data["basis"]
    sec = ff.section(data)
    assert "by_code" not in sec and sec["by_code_count"] == 5


def test_fetch_all_partial_page_failure_degrades_explicitly():
    def fetcher(pn, pz):
        if pn == 2:
            raise RuntimeError("boom")
        return _payload(4, [_row("600601", 5e8), _row("000001", -3e8)])

    data = ff.fetch_all(fetcher=fetcher, page_size=2)
    assert data["complete"] is False
    assert data["missing_pages"] == [2] and "boom" in data["errors"]["2"]
    assert data["fetched"] == 2 and data["main_inflow_top"]


def test_fetch_all_tops_exclude_missing_main_net():
    rows = [_row("600601", 5e8), _row("000001", -3e8),
            {"f12": "000003", "f14": "PT金田A", "f62": "-"}]
    data = ff.fetch_all(
        fetcher=lambda pn, pz: _payload(3, rows), top=15)
    assert data["fetched"] == 3  # map keeps the delisted row
    assert [r["code"] for r in data["main_outflow_top"]] == \
        ["000001", "600601"]


def test_fetch_all_first_page_failure_and_empty_raise():
    with pytest.raises(RuntimeError):
        ff.fetch_all(fetcher=lambda pn, pz: (_ for _ in ()).throw(
            RuntimeError("down")))
    with pytest.raises(RuntimeError):
        ff.fetch_all(fetcher=lambda pn, pz: _payload(0, []))


def test_get_fund_flow_cache_and_stale_fallback():
    calls = []

    def ok(pn, pz):
        calls.append(pn)
        return _payload(1, [_row("600601", 5e8)])

    data = ff.get_fund_flow(fetcher=ok)
    assert data["fetched"] == 1 and calls == [1]
    again = ff.get_fund_flow(fetcher=ok)  # 300s cache, no refetch
    assert again["cached"] is True and calls == [1]

    def down(pn, pz):
        raise RuntimeError("down")

    stale = ff.get_fund_flow(force=True, fetcher=down)
    assert stale["stale"] is True and stale["cached"] is True
    assert stale["fetched"] == 1


def test_get_fund_flow_no_cache_failure_raises():
    with pytest.raises(RuntimeError):
        ff.get_fund_flow(fetcher=lambda pn, pz: (_ for _ in ()).throw(
            RuntimeError("down")))


def _dummy_stocks(n=1000):
    return [{"code": f"{i:06d}", "name": f"股{i}", "price": 10.0,
             "pct": 1.0, "amount": 1e8, "high": 10.1, "low": 9.9,
             "open": 10.0, "prev_close": 9.9} for i in range(n)]


def test_build_signals_embeds_fund_flow_section(monkeypatch):
    monkeypatch.setattr(cap, "fetch_report", lambda *a, **k: [])
    monkeypatch.setattr(cap, "fetch_json", lambda *a, **k: {})
    monkeypatch.setattr(
        ff, "fetch_page",
        lambda pn, pz=100: _payload(1, [_row("600601", 5e8)]))
    data = cap.build_signals(_dummy_stocks())
    fund = data["fund_flow"]
    assert fund["fetched"] == 1 and fund["complete"] is True
    assert fund["main_inflow_top"][0]["code"] == "600601"
    assert "by_code" not in fund and fund["by_code_count"] == 1
    assert "fund_flow" not in data["errors"]
    assert "资金流" in data["disclaimer"]


def test_build_signals_fund_flow_failure_labelled_not_fatal(monkeypatch):
    monkeypatch.setattr(cap, "fetch_report", lambda *a, **k: [])
    monkeypatch.setattr(cap, "fetch_json", lambda *a, **k: {})

    def down(pn, pz=100):
        raise RuntimeError("h5 down")

    monkeypatch.setattr(ff, "fetch_page", down)
    data = cap.build_signals(_dummy_stocks())
    assert "h5 down" in data["errors"]["fund_flow"]
    assert data["fund_flow"]["fetched"] == 0
    assert data["fund_flow"]["main_inflow_top"] == []
    assert "volume_signals" in data  # rest still served


# ---- Tencent volume unit normalisation ----

def _tencent_payload(symbol, volume, adjusted=True):
    key = "qfqday" if adjusted else "day"
    return json.dumps({"data": {symbol: {key: [
        ["2026-12-03", "10", "11", "12", "9", str(volume)]]}}})


def test_tencent_volume_star_shares_others_lots():
    # Measured 2026-12-03: sh688146 Tencent == Sina shares;
    # sh600601 Tencent lots x100 == Sina shares (approx).
    rows = bt.parse_tencent(_tencent_payload("sh688146", 25489580),
                            "sh688146")
    assert rows[0]["volume"] == 25489580
    rows = bt.parse_tencent(_tencent_payload("sh600601", 5164552),
                            "sh600601")
    assert rows[0]["volume"] == 516455200
    # Raw leg too; sz/bj/index symbols judged on the 6-digit code.
    rows = bt.parse_tencent(
        _tencent_payload("sz000001", 100, adjusted=False),
        "sz000001", adjusted=False)
    assert rows[0]["volume"] == 10000
    assert bt.tencent_volume_to_shares("bj920001", 100) == 10000
    assert bt.tencent_volume_to_shares("sh000001", 100) == 10000
    assert bt.tencent_volume_to_shares("sh689009", 100) == 100
    assert bt.tencent_volume_to_shares("688146", 100) == 100


# ---- proxy policy ----

def test_proxy_disabled_by_default_despite_env(monkeypatch):
    for k in ("HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy"):
        monkeypatch.setenv(k, "http://127.0.0.1:9")
    monkeypatch.delenv("GUANLAN_USE_PROXY", raising=False)
    assert http_client.use_proxy() is False
    assert http_client._client_kwargs()["trust_env"] is False
    opener = http_client._urllib_opener()
    handlers = [h for h in opener.handlers
                if isinstance(h, urllib.request.ProxyHandler)]
    # ProxyHandler({}) suppresses proxy handling entirely in
    # build_opener: no handler may carry the env proxy.
    assert all(h.proxies == {} for h in handlers)


def _clean_proxy_env(monkeypatch):
    for k in ("NO_PROXY", "no_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(k, raising=False)
    for k in ("HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy"):
        monkeypatch.setenv(k, "http://127.0.0.1:9")


def test_proxy_opt_in_via_env(monkeypatch):
    _clean_proxy_env(monkeypatch)
    monkeypatch.setenv("GUANLAN_USE_PROXY", "1")
    assert http_client.use_proxy() is True
    assert http_client._client_kwargs()["trust_env"] is True
    opener = http_client._urllib_opener()
    handlers = [h for h in opener.handlers
                if isinstance(h, urllib.request.ProxyHandler)]
    # Default opener reads env proxies (may be empty in CI, but the
    # handler is not the forced-empty direct one).
    assert handlers and handlers[0].proxies.get("http") == \
        "http://127.0.0.1:9"


def test_proxy_toggle_rebuilds_pooled_client(monkeypatch):
    _clean_proxy_env(monkeypatch)
    monkeypatch.delenv("GUANLAN_USE_PROXY", raising=False)
    http_client.close_client()
    first = http_client._get_client()
    assert http_client._client_trust_env is False
    monkeypatch.setenv("GUANLAN_USE_PROXY", "1")
    second = http_client._get_client()
    assert second is not first
    assert http_client._client_trust_env is True
    http_client.close_client()
