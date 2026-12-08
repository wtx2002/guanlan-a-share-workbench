"""2026-12-04 engineering upgrade: http retry policy, contract
validation, circuit breakers, health output, Tushare provider
(zero-key downgrade). All fixtures, no network."""
import os
import sys
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["GUANLAN_NO_COLLECT"] = "1"
os.environ["GUANLAN_DB"] = os.path.join(
    os.path.dirname(__file__), "test_guanlan.db")

import httpx  # noqa: E402
import pytest  # noqa: E402

from app import config, database, http_client, resilience  # noqa: E402
from app.resilience import CircuitBreaker, ContractDriftError, ContractValidator  # noqa: E402
from app.services import fund_flow as ff  # noqa: E402
from app.services import risk_factors as rf  # noqa: E402


@pytest.fixture(autouse=True)
def _reset():
    resilience.reset_breakers_for_tests()
    rf.reset_provider_for_tests()
    ff.reset_cache_for_tests()
    yield
    resilience.reset_breakers_for_tests()
    rf.reset_provider_for_tests()
    ff.reset_cache_for_tests()
    http_client.set_client_for_tests(None)


def _sina_line(symbol="sh600000", price="10.5", fields=33):
    parts = ["测试", "10", "10", price, "10.6", "9.9"] \
        + ["0"] * (fields - 9) + ["2026-12-04", "10:00:00", "00"]
    return f'var hq_str_{symbol}="{",".join(parts[:fields])}";'


# ---- http retry policy ----

def _mock_client(handler):
    client = httpx.Client(transport=httpx.MockTransport(handler))
    http_client.set_client_for_tests(client)
    return client


def test_get_retries_502_then_succeeds(monkeypatch):
    calls = {"n": 0}
    sleeps = []
    monkeypatch.setattr(http_client, "_sleep", sleeps.append)

    def handler(request):
        calls["n"] += 1
        if calls["n"] < 3:
            return httpx.Response(502, text="bad gateway")
        return httpx.Response(200, text="ok")

    client = _mock_client(handler)
    try:
        assert http_client.get_text("https://example.test/x") == "ok"
    finally:
        client.close()
    assert calls["n"] == 3
    assert len(sleeps) == 2
    assert 0.3 <= sleeps[0] <= 0.4 and 0.8 <= sleeps[1] <= 0.9


@pytest.mark.parametrize("status", [401, 403, 404, 429, 500])
def test_get_never_retries_auth_or_rate_limit(monkeypatch, status):
    calls = {"n": 0}
    monkeypatch.setattr(http_client, "_sleep",
                        lambda s: (_ for _ in ()).throw(
                            AssertionError("must not sleep")))

    def handler(request):
        calls["n"] += 1
        return httpx.Response(status, text="no")

    client = _mock_client(handler)
    try:
        with pytest.raises(httpx.HTTPStatusError):
            http_client.get_text("https://example.test/x")
    finally:
        client.close()
    assert calls["n"] == 1


def test_post_never_retries(monkeypatch):
    calls = {"n": 0}
    monkeypatch.setattr(http_client, "_sleep",
                        lambda s: (_ for _ in ()).throw(
                            AssertionError("must not sleep")))

    def handler(request):
        calls["n"] += 1
        return httpx.Response(503, text="down")

    client = _mock_client(handler)
    try:
        with pytest.raises(httpx.HTTPStatusError):
            http_client.request_text("POST", "https://example.test/x",
                                     data=b"a=1")
    finally:
        client.close()
    assert calls["n"] == 1


def test_get_retries_timeout_and_remote_protocol(monkeypatch):
    monkeypatch.setattr(http_client, "_sleep", lambda s: None)
    for exc_factory in (
            lambda req: (_ for _ in ()).throw(
                httpx.ReadTimeout("t", request=req)),
            lambda req: (_ for _ in ()).throw(
                httpx.RemoteProtocolError("p", request=req))):
        calls = {"n": 0}

        def handler(request, _f=exc_factory, _c=calls):
            _c["n"] += 1
            if _c["n"] == 1:
                return _f(request)
            return httpx.Response(200, text="ok")

        client = _mock_client(handler)
        try:
            assert http_client.get_text("https://example.test/x") == "ok"
        finally:
            client.close()
        assert calls["n"] == 2


def test_get_retry_exhaustion_raises(monkeypatch):
    monkeypatch.setattr(http_client, "_sleep", lambda s: None)
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(504, text="gateway timeout")

    client = _mock_client(handler)
    try:
        with pytest.raises(httpx.HTTPStatusError):
            http_client.get_text("https://example.test/x")
    finally:
        client.close()
    assert calls["n"] == 3  # 1 + 2 retries, bounded


# ---- contract validation ----

def test_sina_contract_ok_and_drift_cases():
    text = "\n".join(_sina_line(f"sh600{i:03d}") for i in range(20))
    out = ContractValidator.validate_sina_hq_batch(text)
    assert out["rows"] == 20 and out["valid_price_ratio"] == 1.0
    with pytest.raises(ContractDriftError):
        ContractValidator.validate_sina_hq_batch("")
    with pytest.raises(ContractDriftError):
        ContractValidator.validate_sina_hq_batch("garbage line")
    with pytest.raises(ContractDriftError):  # bad prefix
        ContractValidator.validate_sina_hq_batch(_sina_line("xx600000"))
    with pytest.raises(ContractDriftError):  # too few fields
        ContractValidator.validate_sina_hq_batch(
            _sina_line(fields=10))
    # >5% invalid prices on a real batch = drift
    lines = [_sina_line(f"sh600{i:03d}") for i in range(18)] + \
        [_sina_line("sh600100", price="0"),
         _sina_line("sh600101", price="0")]
    with pytest.raises(ContractDriftError):
        ContractValidator.validate_sina_hq_batch("\n".join(lines))
    # small matched set: one suspended name is not drift
    out = ContractValidator.validate_sina_hq_batch(
        _sina_line(price="0"))
    assert out["valid_price_ratio"] == 0.0


def test_tencent_contract_ok_and_drift():
    import json
    payload = {"data": {"sh600601": {"qfqday": [
        ["2026-12-01", "5", "5", "5", "5", "1000"]]}}}
    assert ContractValidator.validate_tencent_kline(
        json.dumps(payload), "sh600601")["rows"] == 1
    for bad in ("not json", "{}", json.dumps({"data": {}}),
                json.dumps({"data": {"sh600601": {"qfqday": []}}}),
                json.dumps({"data": {"sh600601": {"qfqday": [
                    ["2026-12-01", "5"]]}}}),
                json.dumps({"data": {"sh600601": {"qfqday": [
                    ["bad-date", "5", "5", "5", "5", "1"]]}}}),
                json.dumps({"data": {"sh600601": {"qfqday": [
                    ["2026-12-01", "x", "5", "5", "5", "1"]]}}})):
        with pytest.raises(ContractDriftError):
            ContractValidator.validate_tencent_kline(bad, "sh600601")


def test_eastmoney_h5_degraded_verdict():
    ok = ContractValidator.validate_eastmoney_h5(
        {"data": {"total": 2, "diff": [{"f12": "600601"},
                                       {"f12": "000001"}]}})
    assert ok["ok"] and not ok["degraded"]
    for bad in (None, {}, {"data": {"total": 0, "diff": []}},
                {"data": {"total": 5, "diff": [{"f14": "x"}]}}):
        verdict = ContractValidator.validate_eastmoney_h5(bad)
        assert not verdict["ok"] and verdict["degraded"]
    partial = ContractValidator.validate_eastmoney_h5(
        {"data": {"total": 2, "diff": [{"f12": "600601"},
                                       {"f14": "无代码"}]}})
    assert partial["degraded"] and partial["rows"] == 1


def test_fund_flow_drift_degrades_to_stale_or_raises():
    def ok(pn, pz):
        return {"data": {"total": 1, "diff": [
            {"f12": "600601", "f14": "方正", "f62": 1e8}]}}
    data = ff.get_fund_flow(fetcher=ok)
    assert data["fetched"] == 1
    stale = ff.get_fund_flow(
        force=True, fetcher=lambda pn, pz: {"data": {}})
    assert stale["stale"] is True and stale["degraded"] is True
    ff.reset_cache_for_tests()
    with pytest.raises(ContractDriftError):
        ff.get_fund_flow(fetcher=lambda pn, pz: {"data": {}})


# ---- circuit breaker ----

def test_breaker_three_failures_open_escalating_cooldown():
    now = [1000.0]
    b = CircuitBreaker("t", clock=lambda: now[0])
    for _ in range(2):
        assert b.record_failure("timeout") == "CLOSED"
        assert b.allow()
    assert b.record_failure("timeout") == "OPEN"
    assert b.snapshot()["cooldown_secs"] == 60
    assert not b.allow()
    now[0] += 61
    assert b.allow()          # half-open probe
    assert not b.allow()      # single probe only
    assert b.record_failure("timeout") == "OPEN"
    assert b.snapshot()["cooldown_secs"] == 180
    now[0] += 181
    assert b.allow()
    b.record_success()
    assert b.state == "CLOSED"
    assert b.snapshot()["consecutive_failures"] == 0


@pytest.mark.parametrize("error_type,cooldown", [
    ("contract_drift", 1800), ("http_403", 60), ("http_429", 60)])
def test_breaker_immediate_open(error_type, cooldown):
    b = CircuitBreaker("t", clock=lambda: 0.0)
    assert b.record_failure(error_type) == "OPEN"
    assert b.snapshot()["cooldown_secs"] == cooldown
    assert b.snapshot()["error_type"] == error_type


def test_classify_error_types():
    assert resilience.classify_error(
        ContractDriftError("x")) == "contract_drift"
    assert resilience.classify_error(TimeoutError()) == "timeout"
    req = httpx.Request("GET", "https://example.test")
    resp = httpx.Response(429, request=req)
    assert resilience.classify_error(
        httpx.HTTPStatusError("x", request=req,
                              response=resp)) == "http_429"
    assert resilience.classify_error_text(
        "HTTPStatusError: 502 Bad Gateway") == "http_502"


def test_health_rows_carry_error_type_and_breaker_state(tmp_path):
    database.init_db(str(tmp_path / "t.db"))
    database.save_health("sina_market", False, 123,
                         error="ContractDriftError: fields drift")
    resilience.get_breaker("sina_market").record_failure(
        ContractDriftError("fields drift"))
    rows = {r["source"]: r for r in database.health_rows()}
    row = rows["sina_market"]
    assert row["error_type"] == "contract_drift"
    assert row["breaker_state"] == "OPEN"
    assert row["retry_after_secs"] is not None


# ---- Tushare provider ----

def test_zero_key_pledge_unlock_from_eastmoney(monkeypatch):
    # No Tushare token: pledge/unlock come from Eastmoney tables,
    # only 研发资本化 stays missing.
    monkeypatch.setattr(config, "TUSHARE_TOKEN", "")
    from app.services import datacenter
    monkeypatch.setattr(datacenter, "wait_turn", lambda *a, **k: None)

    def fake_fetch(report, filt, sort="", sort_type=1, page_size=100):
        if report == "RPT_CSDC_LIST":
            return ([{"TRADE_DATE": "2026-12-04",
                      "PLEDGE_RATIO": 12.5}], 1)
        return [], 0

    monkeypatch.setattr(datacenter, "fetch_report", fake_fetch)
    provider = rf.get_provider()
    assert provider.is_configured() is True
    factors = provider.get_risk_factors("000525")
    assert factors["pledge_ratio"] == 12.5
    assert factors["unlock_30d_ratio"] == 0.0
    assert factors["rd_capitalization_ratio"] is None
    check = rf.risk_factor_check("000525", provider=provider)
    assert "全公司质押比例" in check["detail"]


def _fixture_fetcher(pledge=75.0, unlock_ratio=12.0):
    def fetcher(api_name, params, fields):
        if api_name == "pledge_stat":
            return [{"end_date": "20261130", "pledge_ratio": pledge}]
        if api_name == "share_float":
            return [{"float_date": "20261220",
                     "float_ratio": unlock_ratio,
                     "holder_name": "某创投", "share_type": "首发"}]
        if api_name == "balancesheet":
            return [{"end_date": "20260930", "dev_exp": 3e8}]
        if api_name == "income":
            return [{"end_date": "20260930", "rd_exp": 7e8}]
        raise AssertionError(api_name)
    return fetcher


def test_tushare_provider_values_and_red_line():
    provider = rf.TushareRiskFactorProvider(
        "test-token", fetcher=_fixture_fetcher(),
        today=lambda: date(2026, 12, 4))
    assert provider.is_configured()
    factors = provider.get_risk_factors("600601")
    assert factors["pledge_ratio"] == 75.0
    assert factors["unlock_30d_ratio"] == 12.0
    assert factors["rd_capitalization_ratio"] == pytest.approx(30.0)
    check = rf.risk_factor_check("600601", provider=provider)
    assert check["label"] == "异常"  # pledge >70 red line
    assert "质押比例75.0%" in check["detail"]


def test_tushare_provider_missing_fields_never_fabricates():
    provider = rf.TushareRiskFactorProvider(
        "test-token", fetcher=lambda *a: [],
        today=lambda: date(2026, 12, 4))
    factors = provider.get_risk_factors("600601")
    # share_float empty list is a real "no unlock in 30d" answer;
    # pledge/rd stay None, never invented.
    assert factors["pledge_ratio"] is None
    assert factors["rd_capitalization_ratio"] is None
    assert factors["unlock_30d_ratio"] == 0.0


def test_tushare_provider_api_error_degrades():
    def boom(*a):
        raise RuntimeError("points insufficient")
    provider = rf.TushareRiskFactorProvider(
        "test-token", fetcher=boom, today=lambda: date(2026, 12, 4))
    factors = provider.get_risk_factors("600601")
    assert factors["available"] is False
    assert "points insufficient" in factors["reason"]
    check = rf.risk_factor_check("600601", provider=provider)
    assert check["label"] == "无数据"


def test_rate_limiter_enforces_qps():
    now = [0.0]
    sleeps = []

    def fake_sleep(s):
        sleeps.append(s)
        now[0] += s

    limiter = rf._RateLimiter(2.0, clock=lambda: now[0],
                              sleep=fake_sleep)
    limiter.wait()
    limiter.wait()
    limiter.wait()
    assert sleeps == [0.5, 0.5]


def test_drift_sample_payload_head_in_breaker_snapshot():
    with pytest.raises(ContractDriftError) as ei:
        ContractValidator.validate_sina_hq_batch("x" * 500)
    assert ei.value.sample_payload_head.endswith("...")
    assert len(ei.value.sample_payload_head) <= 203
    b = CircuitBreaker("t", clock=lambda: 0.0)
    b.record_failure(ei.value)
    assert b.snapshot()["sample_payload_head"]


@pytest.mark.parametrize("raw,expected", [
    ("600519", "600519.SH"), ("sh600519", "600519.SH"),
    ("000001", "000001.SZ"), ("sz000001", "000001.SZ"),
    ("920001", "920001.BJ"), ("bj920001", "920001.BJ"),
    ("600519.SH", "600519.SH")])
def test_ts_code_normalization(raw, expected):
    assert rf._ts_code(raw) == expected


def test_no_token_makes_zero_tushare_requests(monkeypatch):
    # Eastmoney pledge/unlock may fetch; the optional Tushare
    # endpoint (request_text POST) must not be touched.
    monkeypatch.setattr(config, "TUSHARE_TOKEN", "")
    calls = {"n": 0}

    def counting(*a, **k):
        calls["n"] += 1
        raise AssertionError("tushare must not be touched")

    monkeypatch.setattr(http_client, "request_text", counting)
    from app.services import datacenter
    monkeypatch.setattr(datacenter, "wait_turn", lambda *a, **k: None)
    monkeypatch.setattr(datacenter, "fetch_report",
                        lambda *a, **k: ([], 0))
    provider = rf.get_provider()
    factors = provider.get_risk_factors("000525")
    assert factors["unlock_30d_ratio"] == 0.0
    assert calls["n"] == 0


def test_token_never_in_repr():
    provider = rf.TushareRiskFactorProvider("secret-token-value")
    assert "secret-token-value" not in repr(provider)


def test_execute_with_resilience_fallback_and_short_circuit():
    reg = resilience.default_registry
    data, meta = reg.execute_with_resilience(
        "sina_batch", lambda: [1, 2], fallback_fn=lambda: [])
    assert data == [1, 2] and meta["degraded"] is False
    # drift opens immediately; next call short-circuits to fallback
    def drift():
        raise ContractDriftError("shape changed", sample="x" * 300)
    data, meta = reg.execute_with_resilience(
        "sina_batch", drift, fallback_fn=lambda: [])
    assert data == [] and meta["breaker_state"] == "OPEN"
    assert meta["error_type"] == "contract_drift"
    assert meta["cooldown_remaining_sec"] > 0
    assert meta["sample_payload_head"]
    called = {"n": 0}
    data, meta = reg.execute_with_resilience(
        "sina_batch",
        lambda: called.__setitem__("n", called["n"] + 1),
        fallback_fn=lambda: ["fallback"])
    assert data == ["fallback"] and meta["short_circuited"] is True
    assert called["n"] == 0  # upstream not touched while OPEN


def test_selftest_source_resilience_additive(tmp_path):
    from app.services import ops as ops_svc
    from app.state import state
    database.init_db(str(tmp_path / "t.db"))
    resilience.get_breaker("sina_batch").record_failure(
        ContractDriftError("drift", sample="payload-head"))
    result = ops_svc.selftest(state)
    # original fields unchanged
    assert "ok" in result and "checked_at" in result
    assert isinstance(result["checks"], list)
    sr = result["source_resilience"]
    snap = sr["sources"]["sina_batch"]
    assert snap["breaker_state"] == "OPEN"
    assert snap["error_type"] == "contract_drift"
    assert snap["cooldown_remaining_sec"] > 0
    assert snap["sample_payload_head"] == "payload-head"
    assert result["warnings"]  # degraded -> warnings, still 200 path
