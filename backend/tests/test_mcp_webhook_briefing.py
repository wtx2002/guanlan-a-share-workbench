"""MCP read-only server + webhook push + locked briefings.

No network: webhook transport is monkeypatched at http_client,
MCP tools run against in-memory state + tmp DB.
"""
import json
import os
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["GUANLAN_NO_COLLECT"] = "1"

import pytest

from app import config, database, http_client, mcp_server, resilience
from app.services import briefing, webhook
from app.services.market import MarketState

TZ = ZoneInfo("Asia/Shanghai")


@pytest.fixture()
def tmp_db(tmp_path):
    database.init_db(str(tmp_path / "test.db"))
    yield
    resilience.reset_breakers_for_tests()


def _state():
    state = MarketState()
    state.indices = [{"name": "上证指数", "price": 3600.0, "pct": 0.5}]
    state.stocks = {"600519": {
        "symbol": "sh600519", "code": "600519", "name": "贵州茅台",
        "price": 1500.0, "pct": 1.25, "amount": 3.2e9}}
    state.news = [{"time": "2026-12-04 09:00:00", "text": "传闻测试",
                   "source": "rumor", "credibility": "rumor_unverified"}]
    state.quote_time = "2026-12-04T15:00:00"
    return state


# ---- MCP protocol ----

def test_mcp_initialize_and_tools_list(tmp_db):
    resp = mcp_server.handle({
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2024-11-05"}})
    assert resp["result"]["protocolVersion"] == "2024-11-05"
    assert resp["result"]["serverInfo"]["name"] == "guanlan"
    # notification: no response
    assert mcp_server.handle({
        "jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    resp = mcp_server.handle(
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    names = {t["name"] for t in resp["result"]["tools"]}
    assert names == {"market_snapshot", "stock_quote", "stock_card",
                     "financial_check", "watchlist", "news_events",
                     "knowledge_search", "picks",
                     "institution_signals"}
    # read-only boundary: no write/order/backup tools exposed
    assert not names & {"add_watchlist", "create_alert", "backup",
                        "restore", "place_order"}


def test_mcp_tool_call_and_unknown(tmp_db, monkeypatch):
    from app import state as state_mod
    monkeypatch.setattr(state_mod.state, "indices",
                        [{"name": "上证指数", "price": 3600.0,
                          "pct": 0.5}])
    resp = mcp_server.handle({
        "jsonrpc": "2.0", "id": 3, "method": "tools/call",
        "params": {"name": "market_snapshot", "arguments": {}}})
    assert resp["result"]["isError"] is False
    payload = json.loads(resp["result"]["content"][0]["text"])
    assert payload["indices"][0]["name"] == "上证指数"
    resp = mcp_server.handle({
        "jsonrpc": "2.0", "id": 4, "method": "tools/call",
        "params": {"name": "place_order", "arguments": {}}})
    assert resp["error"]["code"] == -32603
    resp = mcp_server.handle(
        {"jsonrpc": "2.0", "id": 5, "method": "nope"})
    assert resp["error"]["code"] == -32601


def test_mcp_knowledge_search(tmp_db):
    resp = mcp_server.handle({
        "jsonrpc": "2.0", "id": 6, "method": "tools/call",
        "params": {"name": "knowledge_search",
                   "arguments": {"q": "排雷"}}})
    payload = json.loads(resp["result"]["content"][0]["text"])
    assert payload["items"]  # KB hits with citations
    assert payload["items"][0]["citation"]


# ---- webhook ----

def test_webhook_payload_shapes():
    assert webhook.build_payload("hi", "feishu") == {
        "msg_type": "text", "content": {"text": "hi"}}
    assert webhook.build_payload("hi", "wecom") == {
        "msgtype": "text", "text": {"content": "hi"}}
    with pytest.raises(ValueError):
        webhook.build_payload("hi", "slack")
    long = webhook.build_payload("x" * 5000, "feishu")
    assert "已截断" in long["content"]["text"]


def test_webhook_unconfigured_zero_requests(monkeypatch):
    calls = []
    monkeypatch.setattr(http_client, "request_bytes",
                        lambda *a, **k: calls.append(a))
    monkeypatch.setattr(config, "WEBHOOK_URL", "")
    assert webhook.send_text("hi")["status"] == "disabled"
    assert webhook.notify_alerts([{"code": "600519"}])["status"] \
        == "disabled"
    assert calls == []  # zero outbound requests


def test_webhook_send_and_failure_breaker(monkeypatch):
    resilience.reset_breakers_for_tests()
    sent = []
    monkeypatch.setattr(
        http_client, "request_bytes",
        lambda method, url, **k: sent.append((method, url, k)) or b"{}")
    out = webhook.send_text("hi", url="https://example.invalid/hook",
                            kind="wecom")
    assert out["status"] == "sent"
    body = json.loads(sent[0][2]["data"])
    assert body == {"msgtype": "text", "text": {"content": "hi"}}

    def boom(*a, **k):
        raise RuntimeError("down")
    monkeypatch.setattr(http_client, "request_bytes", boom)
    for _ in range(3):  # 3 consecutive failures open the breaker
        assert webhook.send_text(
            "hi", url="https://example.invalid/hook")["status"] \
            == "failed"
    assert webhook.send_text(
        "hi", url="https://example.invalid/hook")["status"] \
        == "dropped"
    resilience.reset_breakers_for_tests()


# ---- briefing lock ----

def test_briefing_generate_lock_verify(tmp_db, monkeypatch):
    monkeypatch.setattr(config, "WEBHOOK_URL", "")
    database.add_watch("sh600519", "600519", "贵州茅台")
    now = datetime(2026, 12, 4, 15, 10, tzinfo=TZ)  # Friday
    record = briefing.generate(_state(), "postclose", now=now)
    assert record["push_status"] == "disabled"  # zero-request push
    assert briefing.verify(record) is True
    assert record["payload"]["watchlist"][0]["pct"] == 1.25
    # rumor label preserved, never spun as fact
    assert record["payload"]["news"][0]["label"] == "传闻未证实"
    # idempotent: second generation same day/kind is a no-op
    assert briefing.generate(_state(), "postclose", now=now) is None
    # tamper detection: edited payload fails verification
    forged = dict(record)
    forged["payload"] = {**record["payload"], "summary": {"up": 9999}}
    assert briefing.verify(forged) is False
    text = briefing.render_text(record["payload"])
    assert "盘后简报" in text and "锁定哈希" in text


def test_briefing_due_kinds(tmp_db):
    # Friday 09:12: preopen due; Saturday: nothing due
    fri = datetime(2026, 12, 4, 9, 12, tzinfo=TZ)
    assert briefing.due_kinds(fri) == ["preopen"]
    sat = datetime(2026, 12, 5, 9, 12, tzinfo=TZ)
    assert briefing.due_kinds(sat) == []
    # before slot / past grace: not due
    assert briefing.due_kinds(
        datetime(2026, 12, 4, 9, 5, tzinfo=TZ)) == []
    assert briefing.due_kinds(
        datetime(2026, 12, 4, 13, 0, tzinfo=TZ)) == []
