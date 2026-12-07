"""Trading-discipline engine: manual positions, rule alerts."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["GUANLAN_NO_COLLECT"] = "1"

import pytest
from fastapi.testclient import TestClient

from app import database
from app.main import app
from app.services import discipline, webhook


@pytest.fixture()
def tmp_db(tmp_path):
    database.init_db(str(tmp_path / "test.db"))


def test_discipline_rules_weight_stop_loss(tmp_db):
    row = discipline.create(
        {"code": "000525", "shares": 900, "cost": 5.776,
         "stop_loss": 5.37, "total_assets": 5092.39},
        stocks={"000525": {"name": "红太阳", "price": 5.24}})
    assert row["symbol"] == "sz000525"
    report = discipline.evaluate(
        stocks={"000525": {"name": "红太阳", "price": 5.24}})
    item = report["items"][0]
    assert item["market_value"] == 4716.0
    assert item["weight_pct"] > 90
    assert item["pnl_pct"] < -7
    kinds = {a["kind"] for a in report["alerts"]}
    assert kinds == {"weight_strong", "stop_broken", "loss_warn"}


def test_discipline_missing_quote_and_assets(tmp_db):
    discipline.create({"code": "600519", "shares": 100, "cost": 1500})
    report = discipline.evaluate(stocks={})
    item = report["items"][0]
    assert item["quote_missing"] is True
    assert item["weight_pct"] is None
    assert report["total_assets_missing"] is True
    assert report["alerts"] == []


def test_discipline_validation(tmp_db):
    with pytest.raises(ValueError):
        discipline.create({"code": "600519", "shares": 0, "cost": 1})
    with pytest.raises(ValueError):
        discipline.set_total_assets(-1)


def test_discipline_webhook_dedupe_per_day(tmp_db, monkeypatch):
    discipline.create(
        {"code": "000525", "shares": 900, "cost": 5.776,
         "stop_loss": 5.37, "total_assets": 5092.39})
    sent = []
    monkeypatch.setattr(webhook, "configured", lambda: True)
    monkeypatch.setattr(
        webhook, "send_text_async",
        lambda text: sent.append(text) or {"status": "queued"})
    stocks = {"000525": {"name": "红太阳", "price": 5.24}}
    discipline.notify_new_alerts(stocks)
    discipline.notify_new_alerts(stocks)
    assert len(sent) == 1
    assert "不自动下单" in sent[0]


def test_positions_api(tmp_db):
    with TestClient(app) as client:
        resp = client.post("/api/v1/positions", json={
            "code": "000525", "shares": 900, "cost": 5.776,
            "stop_loss": 5.37, "total_assets": 5092.39})
        assert resp.status_code == 200
        assert resp.json()["total_assets"] == 5092.39
        pos_id = resp.json()["item"]["id"]
        resp = client.delete(f"/api/v1/positions/{pos_id}")
        assert resp.status_code == 200
        assert resp.json()["items"] == []
        assert client.post("/api/v1/positions", json={
            "code": "x", "shares": 1, "cost": 1}).status_code == 400


def test_discipline_zero_cost_take_profit_and_trailing(tmp_db):
    # Regression: legacy/manual cost=0 row. pnl_pct is None, so the
    # take-profit-by-price text must not format None, and the
    # trailing check must not divide by cost.
    pos = {"id": 1, "symbol": "sz000001", "code": "000001",
           "name": "测试股", "shares": 100, "cost": 0, "status": "open",
           "take_profit_price": 10.0, "trailing_activate_pct": 10,
           "trailing_drawdown_pct": 5, "peak_price": 12.0}
    report = discipline.evaluate(
        positions=[pos], stocks={"000001": {"price": 11.0}},
        assets=100000)
    assert report["items"][0]["pnl_pct"] is None
    kinds = {a["kind"]: a["text"] for a in report["alerts"]}
    assert "浮盈无数据" in kinds["take_profit"]
    assert "trailing_lock" not in kinds
    # Normal cost keeps the original percent text.
    pos = {**pos, "cost": 10.0, "peak_price": 10.0}
    report = discipline.evaluate(
        positions=[pos], stocks={"000001": {"price": 12.5}},
        assets=100000)
    kinds = {a["kind"]: a["text"] for a in report["alerts"]}
    assert "浮盈25.0%" in kinds["take_profit"]
