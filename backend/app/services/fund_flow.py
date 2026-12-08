"""东财 H5 资金流向: per-stock 四档净额 + 主力净流入/流出榜.

Source (verified live 2026-12-03 22:3x in this environment):
GET https://emdatah5.eastmoney.com/dc/ZJLX/getZDYLBData with
fields=f12,f14,f2,f3,f62,f184,f66,f72,f78,f84, pn/pz (pz<=100),
fid=f62, po=1, fs=m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23 and the H5
Referer. Returned total=5566; diff rows carry f62 主力净额 /
f66 超大单 / f72 大单 / f78 中单 / f84 小单 (yuan) and
f184 主力净占比 (%). Single page ~0.9-1.5s. The classic push2
clist endpoint returned 502 in the same environment, hence H5.

口径: 四档是东财按单笔成交金额分档的统计（主力=超大单+大单），
不是真实账户/席位数据，与 capital.volume_signals 的量价推断
口径不同。本模块只作证据/展示，不参与 AI 评分权重（未经
样本外验证不擅自改规则）。

Fetch shape: page 1 first (learns total), remaining pages with
bounded concurrency; a failed page degrades explicitly
(complete=False + missing_pages) instead of silently truncating.
300s cache; on total failure the stale cache is served labelled
stale=True. No cache + failure raises (caller labels the error).
"""
import json
import logging
import math
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from zoneinfo import ZoneInfo

from .. import http_client, resilience
from ..resilience import ContractDriftError, ContractValidator

logger = logging.getLogger(__name__)

URL = "https://emdatah5.eastmoney.com/dc/ZJLX/getZDYLBData"
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                   "AppleWebKit/537.36 Chrome/126 Safari/537.36"),
    "Referer": "https://emdatah5.eastmoney.com/dc/zjlx/index",
    "Accept": "*/*",
}
# Public H5 page token (same value the H5 page itself sends; not a
# credential). If Eastmoney rotates it, fetches fail loudly into
# errors/stale rather than returning fabricated data.
_UT = "fa5fd1943c7b386f172d6893dbfba10b"
FIELDS = "f12,f14,f2,f3,f62,f184,f66,f72,f78,f84"
FS = "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23"
PAGE_SIZE = 100          # endpoint cap per page
MAX_WORKERS = 8
CACHE_TTL = 300

SOURCE = "东方财富资金流向（手机页面接口，按单笔金额分档）"
BASIS = ("四档净额为东财按单笔金额分档统计（主力净额=超大单+大单），"
         "非真实账户/席位数据；与量价推断信号口径不同，"
         "仅作证据/展示，不参与AI评分权重。")

_cache = {"ts": 0.0, "data": None}
_lock = threading.Lock()


def _f(v):
    """Eastmoney numeric or None for '-'/missing (never fake 0)."""
    if v is None or v == "-" or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _yi(v):
    return round(v / 1e8, 2) if v is not None else None


def parse_page(payload):
    """One H5 payload -> (total, rows). diff may be a list or a
    dict keyed by index (both shapes seen from Eastmoney)."""
    data = (payload or {}).get("data") or {}
    total = int(data.get("total") or 0)
    diff = data.get("diff") or []
    if isinstance(diff, dict):
        diff = [diff[k] for k in sorted(diff, key=lambda x: str(x))]
    rows = []
    for r in diff:
        if not isinstance(r, dict):
            continue
        code = str(r.get("f12") or "").strip()
        if not code:
            continue
        main, super_large = _f(r.get("f62")), _f(r.get("f66"))
        large, medium, small = _f(r.get("f72")), _f(r.get("f78")), \
            _f(r.get("f84"))
        rows.append({
            "code": code,
            "name": str(r.get("f14") or ""),
            "price": _f(r.get("f2")),
            "pct": _f(r.get("f3")),
            "main_net": main, "main_net_yi": _yi(main),
            "main_pct": _f(r.get("f184")),
            "super_large_net": super_large,
            "super_large_yi": _yi(super_large),
            "large_net": large, "large_yi": _yi(large),
            "medium_net": medium, "medium_yi": _yi(medium),
            "small_net": small, "small_yi": _yi(small),
        })
    return total, rows


def fetch_page(pn, pz=PAGE_SIZE, timeout=15):
    params = {"fields": FIELDS, "pn": pn, "pz": pz, "fid": "f62",
              "po": 1, "fs": FS, "ut": _UT}
    text = http_client.get_text(
        f"{URL}?{urllib.parse.urlencode(params)}",
        timeout=timeout, headers=HEADERS)
    return json.loads(text)


def _top_row(row):
    return {k: row[k] for k in (
        "code", "name", "price", "pct", "main_net_yi", "main_pct",
        "super_large_yi", "large_yi", "medium_yi", "small_yi")}


def fetch_all(fetcher=None, page_size=PAGE_SIZE,
              max_workers=MAX_WORKERS, top=15):
    """Full-market fund flow. fetcher(pn, pz) -> payload (tests
    inject fixtures; default hits the H5 endpoint).

    Page 1 failure raises. Later page failures degrade: the
    result is marked complete=False with missing_pages/errors,
    tops are computed from what was fetched and labelled as such
    via the complete flag — never silently presented as full."""
    fetcher = fetcher or fetch_page
    first_payload = fetcher(1, page_size)
    verdict = ContractValidator.validate_eastmoney_h5(first_payload)
    if not verdict["ok"] and not verdict["rows"]:
        # Shape drift with nothing usable: degrade via caller
        # (stale cache / empty section), never fabricate rows.
        raise ContractDriftError(
            f"eastmoney H5 contract degraded: {verdict['reasons']}")
    total, rows = parse_page(first_payload)
    if total <= 0 or not rows:
        raise RuntimeError(f"fund flow empty: total={total}")
    pages = math.ceil(total / page_size)
    missing, errors = [], {}
    if pages > 1:
        def one(pn):
            return pn, parse_page(fetcher(pn, page_size))[1]
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = {pool.submit(one, pn): pn
                       for pn in range(2, pages + 1)}
            for fut, pn in futures.items():
                try:
                    rows.extend(fut.result()[1])
                except Exception as e:
                    missing.append(pn)
                    errors[str(pn)] = f"{type(e).__name__}: {e}"
                    logger.warning("fund flow page %s failed", pn,
                                   exc_info=True)
    by_code = {}
    for row in rows:  # dedupe: page drift can repeat a code
        by_code.setdefault(row["code"], row)
    # Tops only from rows with a real main_net: delisted rows
    # carry f62="-" (None) and must not surface as top outflow.
    ranked = sorted(
        (r for r in by_code.values() if r["main_net"] is not None),
        key=lambda r: r["main_net"], reverse=True)
    return {
        "source": SOURCE,
        "basis": BASIS,
        "updated_at": datetime.now(
            ZoneInfo("Asia/Shanghai")).isoformat(timespec="seconds"),
        "stale": False,
        "cached": False,
        "total": total,
        "fetched": len(by_code),
        "complete": not missing and verdict["ok"],
        "degraded": bool(missing) or not verdict["ok"],
        "contract_reasons": verdict["reasons"],
        "missing_pages": sorted(missing),
        "errors": errors,
        "main_inflow_top": [_top_row(r) for r in ranked[:top]],
        "main_outflow_top": [_top_row(r) for r in
                             reversed(ranked[-top:])] if ranked else [],
        "by_code": by_code,
    }


def section(data):
    """API section for capital/signals: meta + tops, without the
    full per-stock map (5566 rows would bloat every signals
    response; per-stock lookup goes through get_fund_flow() /
    GET /api/v1/capital/fund-flow/{code})."""
    out = {k: v for k, v in data.items() if k != "by_code"}
    out["by_code_count"] = len(data.get("by_code") or {})
    return out


def empty_section(error):
    return {"source": SOURCE, "basis": BASIS, "updated_at": "",
            "stale": False, "cached": False, "total": 0, "fetched": 0,
            "complete": False, "degraded": True, "missing_pages": [],
            "errors": {}, "error": str(error),
            "main_inflow_top": [], "main_outflow_top": [],
            "by_code_count": 0}


def get_fund_flow(force=False, fetcher=None):
    """Cached (300s) full fund flow incl. by_code map. On fetch
    failure serve the stale cache labelled stale=True; with no
    cache the exception propagates for the caller to label."""
    breaker = resilience.get_breaker("eastmoney_h5")
    with _lock:
        fresh = _cache["data"] and \
            time.time() - _cache["ts"] < CACHE_TTL
        if fresh and not force:
            return {**_cache["data"], "cached": True}
        if fetcher is None and not breaker.allow():
            if _cache["data"]:
                return {**_cache["data"], "stale": True,
                        "cached": True, "degraded": True}
            raise resilience.CircuitOpenError(
                "eastmoney_h5 circuit OPEN")
        try:
            data = fetch_all(fetcher=fetcher)
        except Exception as e:
            if fetcher is None:
                breaker.record_failure(e)
            logger.warning("fund flow fetch failed", exc_info=True)
            if _cache["data"]:
                return {**_cache["data"], "stale": True,
                        "cached": True, "degraded": True}
            raise
        if fetcher is None:
            breaker.record_success()
        _cache.update(ts=time.time(), data=data)
        return data


def reset_cache_for_tests():
    with _lock:
        _cache.update(ts=0.0, data=None)
