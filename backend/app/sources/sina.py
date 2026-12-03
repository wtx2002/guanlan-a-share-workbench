"""Sina market data connectors (verified 2026-12-02/03).

Fast path: cached symbol list + hq.sinajs.cn batch quotes (800 symbols per
request, 16 concurrent batches; 1000/request returns HTTP 431). Paginated
Market_Center.getHQNodeData is the fallback and the symbol-list source.
All Sina responses are GBK and need a Referer header.
"""
import json
import logging
import re
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
logger = logging.getLogger(__name__)

HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                   "AppleWebKit/537.36 Chrome/126 Safari/537.36"),
    "Referer": "https://finance.sina.com.cn/",
    "Accept": "*/*",
}
NODE_URL = ("https://vip.stock.finance.sina.com.cn/quotes_service/api/"
            "json_v2.php/Market_Center.getHQNodeData")
COUNT_URL = ("https://vip.stock.finance.sina.com.cn/quotes_service/api/"
             "json_v2.php/Market_Center.getHQNodeStockCount")
INDUSTRY_URL = "https://vip.stock.finance.sina.com.cn/q/view/newSinaHy.php"
CONCEPT_URL = "https://vip.stock.finance.sina.com.cn/q/view/newFLJK.php?param=class"
INDEX_SYMBOLS = ["sh000001", "sz399001", "sz399006", "sh000688",
                 "sh000300", "sh000016", "sh000905", "bj899050"]


def fetch_text(url, timeout=12, encoding="gbk"):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode(encoding, "replace")


def num(v, default=0.0):
    try:
        if v in (None, "", "-"):
            return default
        return float(v)
    except (TypeError, ValueError):
        return default


def parse_node_page(text):
    """One page of getHQNodeData JSON -> normalised quote rows."""
    data = json.loads(text)
    rows = []
    for r in data if isinstance(data, list) else []:
        if not r.get("code"):
            continue
        rows.append({
            "symbol": str(r.get("symbol") or ""), "code": str(r["code"]),
            "name": str(r.get("name") or ""), "price": num(r.get("trade")),
            "pct": num(r.get("changepercent")), "amount": num(r.get("amount")),
            "high": num(r.get("high")), "low": num(r.get("low")),
            "open": num(r.get("open")), "prev_close": num(r.get("settlement")),
            "turnover": num(r.get("turnoverratio")), "per": num(r.get("per")),
            "pb": num(r.get("pb")), "mktcap": num(r.get("mktcap")),
            "nmc": num(r.get("nmc")),
        })
    return rows


def parse_hq_batch(text, meta_by_symbol=None):
    """hq.sinajs.cn batch response -> normalised quote rows."""
    meta_by_symbol = meta_by_symbol or {}
    rows = []
    for line in text.splitlines():
        m = re.match(r'var hq_str_([a-z]{2}\d+)="(.*)";', line.strip())
        if not m:
            continue
        symbol, parts = m.group(1), m.group(2).split(",")
        if len(parts) < 10 or not parts[0]:
            continue
        meta = meta_by_symbol.get(symbol) or {}
        price, prev = num(parts[3]), num(parts[2])
        rows.append({
            "symbol": symbol, "code": meta.get("code") or symbol[2:],
            "name": parts[0] or meta.get("name") or "", "price": price,
            "pct": (price / prev - 1) * 100 if prev > 0 and price > 0 else 0.0,
            "amount": num(parts[9]), "high": num(parts[4]),
            "low": num(parts[5]), "open": num(parts[1]), "prev_close": prev,
            # 行情时间 (source tick time), distinct from collection time.
            "quote_time": (f"{parts[30]} {parts[31]}"
                           if len(parts) > 31 and parts[30] else None),
        })
    return rows


def parse_sector_table(text, kind):
    """newSinaHy.php / newFLJK.php JS object -> sector dict by code."""
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("sector table parse failed")
    obj = json.loads(m.group(0))
    out = {}
    for label, val in obj.items():
        parts = str(val).split(",")
        if len(parts) < 13:
            continue
        out[label] = {
            "code": label, "kind": kind, "name": parts[1],
            "count": int(num(parts[2])), "pct": num(parts[5]),
            "amount": num(parts[7]), "leader_symbol": parts[8],
            "leader_pct": num(parts[9]), "leader": parts[12],
        }
    return out


def fetch_symbol_list_checked(node="hs_a"):
    """Paginated listing with completeness metadata -> (raw_rows, total).

    A failed page raises instead of posing as an empty page (PR1:
    缺批不能当全市场). Raw rows keep duplicates so snapshot
    validation can see page overlap/shifting."""
    def get(page):
        params = urllib.parse.urlencode({
            "page": page, "num": 100, "sort": "symbol", "asc": 1,
            "node": node, "symbol": "", "_s_r_a": "page"})
        return parse_node_page(fetch_text(f"{NODE_URL}?{params}"))

    first = get(1)
    if not first:
        raise RuntimeError(f"sina node {node}: first page empty")
    total = 0
    m = re.search(r"\d+", fetch_text(f"{COUNT_URL}?node={node}"))
    total = int(m.group(0)) if m else 0
    if not total:
        raise RuntimeError(f"sina node {node}: count unavailable")
    pages = list(range(1, (total + 99) // 100 + 1))
    rows = list(first)
    with ThreadPoolExecutor(max_workers=16) as ex:
        for chunk in ex.map(get, pages[1:]):
            rows.extend(chunk)
    return rows, total


def fetch_symbol_list(node="hs_a"):
    """Full paginated listing (100/page), deduped. Raises on page
    failure; callers needing completeness use the checked variant."""
    rows, _total = fetch_symbol_list_checked(node)
    seen, out = set(), []
    for r in rows:
        if r["symbol"] not in seen:
            seen.add(r["symbol"])
            out.append(r)
    return out


def fetch_quotes_batch(symbols, batch_size=800, workers=16):
    """Fast path: 800 symbols/request, 16 concurrent batches."""
    batches = [symbols[i:i + batch_size]
               for i in range(0, len(symbols), batch_size)]

    def get(batch):
        url = "https://hq.sinajs.cn/list=" + ",".join(b["symbol"] for b in batch)
        return parse_hq_batch(fetch_text(url, timeout=10),
                              {b["symbol"]: b for b in batch})

    rows = []
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for chunk in ex.map(get, batches):
            rows.extend(chunk)
    return rows


def fetch_indices():
    url = "https://hq.sinajs.cn/list=" + ",".join(INDEX_SYMBOLS)
    return parse_hq_batch(fetch_text(url, timeout=10))


def fetch_sectors():
    with ThreadPoolExecutor(max_workers=2) as ex:
        f_ind = ex.submit(fetch_text, INDUSTRY_URL)
        f_con = ex.submit(fetch_text, CONCEPT_URL)
        industry = parse_sector_table(f_ind.result(), "industry")
        concept = parse_sector_table(f_con.result(), "concept")
    return industry, concept


BOARD_CODE_RE = re.compile(r"^(new|gn)_[a-z0-9_]+$")


def fetch_board_constituents(code, timeout=8):
    """Constituent quotes for one Sina sector node (e.g. new_blhy).

    Verified 2026-12-03 in this environment: new_blhy returned 19 rows
    matching the sector table count and leader (sh600876), gn_hwqc
    returned 97 rows matching its count endpoint. Eastmoney push2
    returned 502 and push2delay dropped the connection in the same
    probe, so Sina node is the implemented source. Raises on failure;
    callers must label stale/error instead of inventing rows.
    """
    code = str(code or "").strip().lower()
    if not BOARD_CODE_RE.match(code):
        raise ValueError(f"invalid board code: {code!r}")
    count = 0
    m = re.search(r"\d+", fetch_text(f"{COUNT_URL}?node={code}",
                                     timeout=timeout))
    count = int(m.group(0)) if m else 0
    pages = max(1, (count + 99) // 100)
    rows, seen = [], set()
    for page in range(1, pages + 1):
        params = urllib.parse.urlencode({
            "page": page, "num": 100, "sort": "changepercent", "asc": 0,
            "node": code, "symbol": "", "_s_r_a": "page"})
        for r in parse_node_page(fetch_text(f"{NODE_URL}?{params}",
                                            timeout=timeout)):
            if r["symbol"] not in seen:
                seen.add(r["symbol"])
                rows.append(r)
    if not rows:
        raise RuntimeError(f"board {code}: source returned no constituents")
    rows.sort(key=lambda r: r["pct"], reverse=True)
    return rows
