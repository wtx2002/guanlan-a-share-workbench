"""Announcement PDF fact extraction + safety checks."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["GUANLAN_NO_COLLECT"] = "1"

import pytest

from app import database
from app.services import announcement_pdf as pdf

TEXT = ("公司前三季度实现营业收入2,181,866,353.04元，"
        "归属于上市公司股东的净利润61,578,206.29元，"
        "归属于上市公司股东的扣除非经常性损益的净利润"
        "亏损88,989,332.81元。控股股东质押比例为72.5%，"
        "拟回购金额不低于5,000万元，公司董事减持100万股。")


def test_extract_facts_with_context_and_loss_sign():
    facts = {f["kind"]: f for f in pdf.extract_facts(TEXT)}
    assert facts["revenue"]["value"] == "2,181,866,353.04元"
    assert facts["net_profit"]["value"] == "61,578,206.29元"
    assert facts["net_profit_deducted"]["value"] == \
        "-88,989,332.81元"
    assert facts["pledge"]["value"] == "72.5%"
    assert "营业收入" in facts["revenue"]["context"]


def test_download_rejects_non_pdf_path():
    with pytest.raises(ValueError):
        pdf.download_pdf("../etc/passwd")
    with pytest.raises(ValueError):
        pdf.download_pdf("finalpage/x.html")


def test_parse_failure_is_explicit(tmp_path, monkeypatch):
    database.init_db(str(tmp_path / "t.db"))
    monkeypatch.setattr(pdf, "list_announcements", lambda code, limit=5: {
        "status": "ok", "error": "", "items": [{
            "title": "测试公告", "time": 1,
            "adjunct_url": "finalpage/2026-12-01/1.PDF",
            "size_kb": 10}]})
    monkeypatch.setattr(pdf, "download_pdf",
                        lambda url: (_ for _ in ()).throw(
                            ValueError("下载内容不是PDF（magic校验失败）")))
    result = pdf.parse_latest("000525", limit=1)
    assert result["items"][0]["status"] == "parse_failed"
    assert result["items"][0]["facts"] == []
    assert "magic" in result["items"][0]["error"]
