"""Turn21 merge: anomaly history/stats, picks snapshots/bulletin,
analysis card + rule report, notes symbol/patch."""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["GUANLAN_NO_COLLECT"] = "1"

from app import database
from app.services import analysis_card, picks_history


def _fresh_db(tmp_path):
    database.init_db(str(tmp_path / "t.db"))


def test_anomaly_history_stats(tmp_path):
    _fresh_db(tmp_path)
    ts = int(time.time())
    database.save_anomaly(ts, {"kind": "surge", "code": "600519",
                               "name": "贵州茅台", "pct": 5.0, "ts": ts})
    database.save_anomaly(ts, {"kind": "sector_surge", "code": "new_a",
                               "name": "酿酒行业", "sector_kind": "industry",
                               "pct": 2.1, "ts": ts})
    hist = database.anomaly_history(kind="surge")
    assert len(hist) == 1 and hist[0]["code"] == "600519"
    days = database.anomaly_days()
    assert days and days[0]["count"] == 2
    stats = database.anomaly_stats(date=days[0]["date"])
    assert stats["total"] == 2
    assert stats["by_kind"] == {"surge": 1, "sector_surge": 1}
    assert stats["top_stocks"][0]["code"] == "600519"
    assert stats["top_sectors"][0]["name"] == "酿酒行业"


def test_picks_snapshot_compare_bulletin(tmp_path):
    _fresh_db(tmp_path)
    day1 = {"short": [{"code": "000001", "name": "甲", "score": 70, "pct": 3},
                      {"code": "000002", "name": "乙", "score": 65, "pct": 2}],
            "long": []}
    day2 = {"short": [{"code": "000002", "name": "乙", "score": 72, "pct": 4},
                      {"code": "000003", "name": "丙", "score": 66, "pct": 1}],
            "long": []}
    picks_history.save_all(day1, date="2026-12-02")
    picks_history.save_all(day2, date="2026-12-03")
    assert database.picks_dates() == ["2026-12-03", "2026-12-02"]
    diff = picks_history.compare("short", "2026-12-02", "2026-12-03")
    assert [x["code"] for x in diff["new"]] == ["000003"]
    assert [x["code"] for x in diff["dropped"]] == ["000001"]
    assert diff["moved"][0]["code"] == "000002"
    bulletin = picks_history.bulletin("2026-12-03")
    assert "新进榜" in bulletin["text"] and "丙" in bulletin["text"]
    assert "跌出榜" in bulletin["text"]


def test_notes_symbol_and_patch(tmp_path):
    _fresh_db(tmp_path)
    nid = database.add_note(int(time.time()), "t", "b", ["x"],
                            symbol="sh600519")
    assert database.list_notes(symbol="sh600519")[0]["id"] == nid
    assert database.update_note(nid, title="t2")
    assert database.list_notes()[0]["title"] == "t2"


def test_analysis_card_rumor_and_clarification_not_positive():
    quote = {"symbol": "sz002421", "code": "002421", "name": "达实智能",
             "price": 2.84, "pct": 0.35, "amount": 1.8e8}
    news = [
        {"text": "网传达实智能获大订单", "credibility": "rumor_unverified",
         "score": 9, "stocks": [{"symbol": "sz002421"}]},
        {"text": "达实智能澄清：传闻不实", "credibility": "official",
         "score": 9, "stocks": [{"symbol": "sz002421"}]},
    ]
    card = analysis_card.build_card(quote, news=news)
    labels = [n["label"] for n in card["sections"]["news"]]
    assert labels[0] == "传闻未证实"
    assert "澄清" in labels[1]
    assert any("传闻未证实" in r for r in card["risks"])
    report = analysis_card.build_report(card)
    assert report["engine"] == "rule"
    assert report["evidence"][0]["id"] == "f1"
    assert "非投资建议" in report["disclaimer"]
