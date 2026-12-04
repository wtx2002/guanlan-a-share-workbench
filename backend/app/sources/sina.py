"""Sina market data connectors (verified 2026-12-02/03).

Fast path: cached symbol list + hq.sinajs.cn batch quotes (800 symbols per
request, 16 concurrent batches; 1000/request returns HTTP 431). Paginated
Market_Center.getHQNodeData is the fallback and the symbol-list source.
All Sina responses are GBK-family (decoded as gb18030, a superset)
and need a Referer header.
"""
import json
import logging
import re
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

from .. import http_client
from ..resilience import ContractValidator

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

# Field provenance (annotation only; row shapes are unchanged).
# hq.sinajs.cn batch quotes carry price/amount/high/low/open/
# prev_close/quote_time but NOT turnover/PE/PB/market-cap: those
# fields exist only on the paginated node source, so consumers that
# need them must fill them from there and label each field's source
# and observation time instead of presenting a mixed row as one tick.
HQ_BATCH_FIELDS = ("symbol", "code", "name", "price", "pct", "amount",
                   "volume", "high", "low", "open", "prev_close",
                   "quote_time")
NODE_ONLY_FIELDS = ("turnover", "per", "pb", "mktcap", "nmc")
FIELD_SOURCES = {
    "price": {"hq_batch": "parts[3]", "node_paginated": "trade"},
    "pct": {"hq_batch": "derived:price/prev_close-1",
            "node_paginated": "changepercent"},
    "amount": {"hq_batch": "parts[9]", "node_paginated": "amount"},
    "volume": {"hq_batch": "parts[8] (shares)",
               "node_paginated": None},
    "high": {"hq_batch": "parts[4]", "node_paginated": "high"},
    "low": {"hq_batch": "parts[5]", "node_paginated": "low"},
    "open": {"hq_batch": "parts[1]", "node_paginated": "open"},
    "prev_close": {"hq_batch": "parts[2]",
                   "node_paginated": "settlement"},
    "quote_time": {"hq_batch": "parts[30]+parts[31]",
                   "node_paginated": None},
    "turnover": {"hq_batch": None, "node_paginated": "turnoverratio"},
    "per": {"hq_batch": None, "node_paginated": "per"},
    "pb": {"hq_batch": None, "node_paginated": "pb"},
    "mktcap": {"hq_batch": None, "node_paginated": "mktcap"},
    "nmc": {"hq_batch": None, "node_paginated": "nmc"},
}


def fetch_text(url, timeout=12, encoding="gb18030"):
    # gb18030 is a superset of GBK: rare CJK chars in stock names
    # (e.g. 燊) survive instead of degrading to replacement chars.
    # Pooled keep-alive via http_client; timeout/status semantics
    # unchanged from the urllib era.
    return http_client.get_text(url, timeout=timeout, headers=HEADERS,
                                encoding=encoding)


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
            "amount": num(parts[9]), "volume": num(parts[8]),
            "high": num(parts[4]),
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


def _node_count(node, timeout=12):
    m = re.search(r"\d+", fetch_text(f"{COUNT_URL}?node={node}",
                                     timeout=timeout))
    total = int(m.group(0)) if m else 0
    if not total:
        raise RuntimeError(f"sina node {node}: count unavailable")
    return total


def _node_page(node, page, timeout=12):
    params = urllib.parse.urlencode({
        "page": page, "num": 100, "sort": "symbol", "asc": 1,
        "node": node, "symbol": "", "_s_r_a": "page"})
    return parse_node_page(fetch_text(f"{NODE_URL}?{params}",
                                      timeout=timeout))


def fetch_node_locked(node, timeout=12):
    """Paginated listing locked to one snapshot -> (raw_rows, total).

    Pages are sorted by symbol (stable identity order, not a moving
    pct ranking). The lock: count read before and after must match,
    every non-last page must be full, the last page must hold exactly
    the remainder, identities must not repeat or drift across pages,
    and page 1 re-read at the end must be identical. Any drift
    raises instead of stitching pages from different snapshots."""
    total_before = _node_count(node, timeout)
    pages = (total_before + 99) // 100
    first = _node_page(node, 1, timeout)
    if not first:
        raise RuntimeError(f"sina node {node}: first page empty")
    page_rows = {1: first}
    if pages > 1:
        with ThreadPoolExecutor(max_workers=16) as ex:
            for page, chunk in zip(range(2, pages + 1),
                                   ex.map(lambda p: _node_page(
                                       node, p, timeout),
                                       range(2, pages + 1))):
                page_rows[page] = chunk
    rows = []
    for page in range(1, pages + 1):
        chunk = page_rows[page]
        expected_len = (100 if page < pages
                        else total_before - 100 * (pages - 1))
        if len(chunk) != expected_len:
            raise RuntimeError(
                f"sina node {node}: page {page} drift "
                f"expected {expected_len} rows got {len(chunk)}")
        rows.extend(chunk)
    symbols = [r["symbol"] for r in rows]
    if len(set(symbols)) != len(symbols):
        raise RuntimeError(f"sina node {node}: duplicate identities "
                           "across pages (snapshot drift)")
    if symbols != sorted(symbols):
        raise RuntimeError(f"sina node {node}: page order drift")
    total_after = _node_count(node, timeout)
    if total_after != total_before:
        raise RuntimeError(
            f"sina node {node}: count drift {total_before}->{total_after}")
    if [r["symbol"] for r in _node_page(node, 1, timeout)] != \
            [r["symbol"] for r in first]:
        raise RuntimeError(f"sina node {node}: first page drift")
    return rows, total_before


def fetch_symbol_list_checked(node="hs_a"):
    """Locked paginated listing; see fetch_node_locked. A failed or
    drifting page raises instead of posing as an empty/partial page."""
    return fetch_node_locked(node)


def fetch_symbol_list(node="hs_a"):
    """Full locked paginated listing (100/page), deduped."""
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
        text = fetch_text(url, timeout=10)
        # Contract: prefix / >=32 fields / >=95% valid prices.
        # Drift raises ContractDriftError; collector falls back to
        # the paginated listing and the breaker quarantines.
        ContractValidator.validate_sina_hq_batch(text)
        return parse_hq_batch(text, {b["symbol"]: b for b in batch})

    rows = []
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for chunk in ex.map(get, batches):
            rows.extend(chunk)
    return rows


def fetch_indices():
    url = "https://hq.sinajs.cn/list=" + ",".join(INDEX_SYMBOLS)
    text = fetch_text(url, timeout=10)
    ContractValidator.validate_sina_hq_batch(text)
    return parse_hq_batch(text)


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
    rows, _total = fetch_node_locked(code, timeout=timeout)
    if not rows:
        raise RuntimeError(f"board {code}: source returned no constituents")
    rows.sort(key=lambda r: r["pct"], reverse=True)
    return rows
