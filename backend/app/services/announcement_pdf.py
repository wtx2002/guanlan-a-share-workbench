"""Cninfo announcement PDF parsing into risk-screen evidence.

Flow: cninfo orgId lookup -> hisAnnouncement query -> PDF from
static.cninfo.com.cn only (size-capped, %PDF magic checked) ->
pypdf text -> keyword fact extraction with verbatim context
snippets. Every failure is explicit (status/error); numbers are
never inferred beyond the matched text.
"""
import io
import json
import re
import urllib.request
from urllib.parse import urlencode

from .. import database
from ..http_client import use_proxy

MAX_PDF_BYTES = 10 * 1024 * 1024
MAX_PAGES = 60
STATIC_HOST = "static.cninfo.com.cn"
_HEADERS = {"User-Agent": "Mozilla/5.0",
            "Referer": "https://www.cninfo.com.cn/"}


def _fetch(method, url, data=None, timeout=12):
    # urllib (not the shared httpx client): cninfo needs the env
    # proxy in some deployments and httpx trust_env chokes on
    # IPv6 NO_PROXY entries. Proxy policy mirrors http_client:
    # env proxy only when GUANLAN_USE_PROXY opts in.
    opener = urllib.request.build_opener() if use_proxy() else \
        urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(url, data=data, headers=_HEADERS,
                                 method=method)
    with opener.open(req, timeout=timeout) as resp:
        return resp.read(MAX_PDF_BYTES + 1)

_FACT_PATTERNS = [
    ("revenue", "营业收入",
     r"营业收入[^\d\-]{0,12}(-?[\d,]+\.?\d*)\s*(亿元|万元|元)"),
    ("net_profit", "归母净利润",
     r"归属于上市公司股东的净利润[^\d\-]{0,12}(-?[\d,]+\.?\d*)"
     r"\s*(亿元|万元|元)"),
    ("net_profit_deducted", "扣非净利润",
     r"扣除非经常性损益[^\d\-]{0,20}净利润[^\d\-]{0,12}"
     r"(-?[\d,]+\.?\d*)\s*(亿元|万元|元)"),
    ("buyback", "回购金额",
     r"回购[^\d]{0,20}?(?:金额|资金总额)[^\d\-]{0,12}"
     r"([\d,]+\.?\d*)\s*(亿元|万元|元)"),
    ("increase_holding", "增持",
     r"增持[^\d]{0,20}?([\d,]+\.?\d*)\s*(股|万股|亿元|万元)"),
    ("decrease_holding", "减持",
     r"减持[^\d]{0,20}?([\d,]+\.?\d*)\s*(股|万股|亿元|万元)"),
    ("pledge", "质押比例",
     r"质押[^\d%]{0,20}?([\d,]+\.?\d*)\s*(%)"),
    ("pledge_shares", "质押股数",
     r"质押[^\d]{0,20}?([\d,]+\.?\d*)\s*(股|万股)"),
]


def _org_id(code):
    cached = database.get_setting(f"cninfo_org_{code}")
    if cached:
        return cached
    for name in ("szse_stock.json", "sse_stock.json"):
        try:
            body = _fetch(
                "GET", f"https://www.cninfo.com.cn/new/data/{name}")
            for row in (json.loads(body) or {}).get("stockList", []):
                if row.get("code") == code and row.get("orgId"):
                    database.set_setting(f"cninfo_org_{code}",
                                         row["orgId"])
                    return row["orgId"]
        except Exception:
            continue
    return None


def list_announcements(code, limit=5):
    org = _org_id(code)
    if not org:
        return {"status": "org_not_found", "items": [],
                "error": f"巨潮未找到{code}的orgId"}
    column = "sse" if code.startswith(("6", "9")) else "szse"
    try:
        body = _fetch(
            "POST",
            "https://www.cninfo.com.cn/new/hisAnnouncement/query",
            data=urlencode({"pageNum": "1", "pageSize": str(limit),
                  "column": column, "tabName": "fulltext",
                  "stock": f"{code},{org}", "searchkey": "",
                  "secid": "", "plate": "", "category": "",
                  "trade": "", "seDate": ""}).encode(),
            timeout=12)
        rows = (json.loads(body) or {}).get("announcements") or []
    except Exception as e:
        return {"status": "query_failed", "items": [],
                "error": f"巨潮公告查询失败：{type(e).__name__}"}
    items = [{
        "title": re.sub(r"</?em>", "", r.get("announcementTitle") or ""),
        "time": r.get("announcementTime"),
        "adjunct_url": r.get("adjunctUrl") or "",
        "size_kb": r.get("adjunctSize"),
    } for r in rows]
    return {"status": "ok", "items": items, "error": ""}


def download_pdf(adjunct_url):
    url = f"https://{STATIC_HOST}/{adjunct_url.lstrip('/')}"
    if ".." in adjunct_url or not adjunct_url.lower().endswith(".pdf"):
        raise ValueError("adjunct_url不是PDF路径")
    data = _fetch("GET", url, timeout=24)
    if len(data) > MAX_PDF_BYTES:
        raise ValueError(f"PDF超过{MAX_PDF_BYTES // 1024 // 1024}MB上限")
    if not data.startswith(b"%PDF"):
        raise ValueError("下载内容不是PDF（magic校验失败）")
    return data


def extract_text(pdf_bytes):
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(pdf_bytes))
    if len(reader.pages) > MAX_PAGES:
        raise ValueError(f"PDF页数超过{MAX_PAGES}页上限")
    return "\n".join((page.extract_text() or "")
                     for page in reader.pages)


def extract_facts(text):
    facts, seen = [], set()
    flat = re.sub(r"\s+", "", text or "")
    for kind, label, pattern in _FACT_PATTERNS:
        for match in re.finditer(pattern, flat):
            value = f"{match.group(1)}{match.group(2)}"
            if "亏损" in flat[match.start():match.start(1)] \
                    and not value.startswith("-"):
                value = "-" + value
            if (kind, value) in seen:
                continue
            seen.add((kind, value))
            start = max(0, match.start() - 60)
            facts.append({
                "kind": kind, "label": label, "value": value,
                "context": flat[start:match.end() + 60].strip(),
            })
            if len([f for f in facts if f["kind"] == kind]) >= 3:
                break
    return facts


def parse_latest(code, limit=3):
    listing = list_announcements(code, limit=max(limit, 1))
    if listing["status"] != "ok":
        return {"code": code, "status": listing["status"],
                "error": listing["error"], "items": []}
    items = []
    for ann in listing["items"][:limit]:
        entry = {**ann, "pdf_url":
                 f"https://{STATIC_HOST}/{ann['adjunct_url']}"}
        try:
            text = extract_text(download_pdf(ann["adjunct_url"]))
            if not text.strip():
                entry.update(status="no_text_layer", facts=[],
                             error="PDF无可抽取文本层（可能为扫描件）")
            else:
                entry.update(status="ok", facts=extract_facts(text),
                             text_chars=len(text), error="")
        except Exception as e:  # explicit parse failure, no facts
            entry.update(status="parse_failed", facts=[],
                         error=f"{type(e).__name__}: {e}")
        items.append(entry)
    return {"code": code, "status": "ok", "error": "",
            "items": items,
            "basis": "巨潮公告PDF原文抽取，关键数字带原文上下文；"
                     "解析失败明示，不推断补数"}
