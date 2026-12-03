import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app.sources.sina import (parse_hq_batch, parse_node_page,
                              parse_sector_table)


def test_parse_node_page():
    text = json.dumps([{
        "symbol": "sh600519", "code": "600519", "name": "贵州茅台",
        "trade": 1500.0, "changepercent": 1.25, "amount": 3.2e9,
        "high": 1510.0, "low": 1480.0, "open": 1490.0,
        "settlement": 1481.5}])
    rows = parse_node_page(text)
    assert len(rows) == 1
    assert rows[0]["code"] == "600519" and rows[0]["pct"] == 1.25
    assert rows[0]["prev_close"] == 1481.5


def test_parse_hq_batch_computes_pct():
    text = ('var hq_str_sh600519="贵州茅台,1490.000,1481.500,1500.000,'
            '1510.000,1480.000,1499.000,1500.000,21345,3200000000.000,'
            '100,1499.000,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,'
            '2026-12-02,15:00:00,00";\n'
            'var hq_str_sz000001="";')
    rows = parse_hq_batch(text, {"sh600519": {"code": "600519",
                                              "name": "贵州茅台"}})
    assert len(rows) == 1
    assert rows[0]["price"] == 1500.0
    assert abs(rows[0]["pct"] - (1500 / 1481.5 - 1) * 100) < 1e-9
    assert rows[0]["amount"] == 3.2e9


def test_parse_sector_table():
    payload = {"new_dzxx": "new_dzxx,电子信息,247,14.30,0.50,3.54,0,"
                           "181418670236,sz300366,20.033,0,0,创意信息"}
    text = "var S_Finance_bankuai_sinaindustry = " + json.dumps(
        payload, ensure_ascii=False) + ";"
    sectors = parse_sector_table(text, "industry")
    s = sectors["new_dzxx"]
    assert s["name"] == "电子信息" and s["count"] == 247
    assert s["pct"] == 3.54 and s["leader"] == "创意信息"
    assert s["leader_pct"] == 20.033
