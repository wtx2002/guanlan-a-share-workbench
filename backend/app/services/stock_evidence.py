"""股东户数 + 券商研报: display-only evidence for the stock page.

Sources (Eastmoney free endpoints, verified live by the user):
- 股东户数: datacenter RPT_HOLDERNUM_DET (history; latest table
  RPT_HOLDERNUMLATEST only as labelled fallback when history is
  empty), filtered by SECUCODE="600519.SH" style. Cached 24h.
  Disclosure intervals are irregular: latest is compared with the
  previous disclosure, never dressed up as a fixed quarterly move.
- 券商研报: reportapi.eastmoney.com/report/list, bare code,
  qType=0, begin/end dates required (default last two years),
  first page only. Cached 12h. Ratings and earnings forecasts are
  the broker's opinion, not facts.

Neither feeds scoring or guardrails. New Eastmoney requests go
through datacenter.wait_turn() (serial, >=1s apart), reuse the
circuit breakers, and fail into labelled missing sections instead
of fabricated rows. No burst retries beyond the shared HTTP
client's bounded policy.
"""
import json
import threading
import time
import urllib.parse
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .. import http_client, resilience
from . import datacenter, symbols

TZ = ZoneInfo("Asia/Shanghai")
HOLDER_TTL = 24 * 3600
REPORT_TTL = 12 * 3600
HOLDER_SOURCE = "东方财富股东户数表（历史披露）"
HOLDER_LATEST_SOURCE = "东方财富股东户数表（最新披露，历史表为空时回退）"
REPORT_SOURCE = "东方财富券商研报列表（只接这一路）"
REPORT_URL = "https://reportapi.eastmoney.com/report/list"
REPORT_HEADERS = {
    "User-Agent": "Mozilla/5.0",
    "Referer": "https://data.eastmoney.com/report/",
    "Accept": "*/*",
}

_holder_cache = {}
_report_cache = {}
_lock = threading.Lock()
_inflight = {}
_cache_stats = {"hits": 0, "coalesced": 0, "builds": 0}
CACHE_MAX_ENTRIES = 256


def _now():
    return datetime.now(TZ).isoformat(timespec="seconds")


def _n(v):
    try:
        return float(v) if v is not None and v != "" else None
    except (TypeError, ValueError):
        return None


def _first(row, keys):
    for k in keys:
        if row.get(k) is not None and row.get(k) != "":
            return row.get(k)
    return None


def _date(v):
    return str(v or "")[:10] or None


def _secucode(code):
    sym = symbols.code_to_symbol(code)
    return f"{code}.{sym[:2].upper()}" if sym else code


def _holder_row(row):
    return {
        "report_date": _date(_first(row, (
            "END_DATE", "REPORT_DATE", "HOLD_DATE", "STAT_DATE",
            "DATE"))),
        "notice_date": _date(_first(row, (
            "NOTICE_DATE", "ANNOUNCE_DATE", "PUBLISH_DATE"))),
        "holder_num": _n(_first(row, (
            "HOLDER_NUM", "HOLDER_NUMBER", "TOTAL_HOLDER_NUM",
            "HOLDER_COUNT"))),
        "avg_hold_shares": _n(_first(row, (
            "AVG_FREE_SHARES", "AVG_HOLD_SHARES", "AVG_SHARES"))),
        "avg_hold_amount": _n(_first(row, (
            "AVG_HOLD_AMT", "AVG_MARKET_CAP",
            "AVG_HOLD_MARKET_CAP"))),
    }


def parse_holder_rows(rows, source=HOLDER_SOURCE):
    parsed = [_holder_row(r) for r in rows or [] if isinstance(r, dict)]
    parsed = [r for r in parsed if r["holder_num"] is not None]
    parsed.sort(key=lambda r: r["report_date"] or "", reverse=True)
    # Same report date can repeat; keep the first per date.
    deduped, seen = [], set()
    for r in parsed:
        if r["report_date"] in seen:
            continue
        seen.add(r["report_date"])
        deduped.append(r)
    latest = deduped[0] if deduped else None
    previous = deduped[1] if len(deduped) > 1 else None
    if latest and previous is None and rows:
        # Latest-only table may carry the previous count without
        # its date; show the count, label the date missing.
        raw = max((r for r in rows if isinstance(r, dict)),
                  key=lambda r: str(_first(r, (
                      "END_DATE", "REPORT_DATE", "DATE")) or ""))
        pre = _n(_first(raw, ("PRE_HOLDER_NUM", "PREV_HOLDER_NUM",
                              "LAST_HOLDER_NUM")))
        if pre is not None:
            previous = {"report_date": None, "notice_date": None,
                        "holder_num": pre, "avg_hold_shares": None,
                        "avg_hold_amount": None}
    change = change_pct = None
    if latest and previous and previous["holder_num"]:
        change = latest["holder_num"] - previous["holder_num"]
        change_pct = round(change / previous["holder_num"] * 100, 2)
    return {
        "status": "ok" if latest else "no_data",
        "source": source, "cached": False, "stale": False,
        "fetched_at": _now(), "error": None,
        "latest": latest, "previous": previous,
        "change": change, "change_pct": change_pct,
        "periods": len(deduped),
        "note": ("披露间隔不固定，下面是对照上一次披露，"
                 "不是固定一季环比；只作筹码集中度参考，"
                 "不进评分和护栏。"),
    }


def _fetch_holder(code, fetcher):
    filt = f'(SECUCODE="{_secucode(code)}")'
    if fetcher is not None:
        rows, _total = fetcher("RPT_HOLDERNUM_DET", filt)
        source = HOLDER_SOURCE
        if not rows:
            rows, _total = fetcher("RPT_HOLDERNUMLATEST", filt)
            source = HOLDER_LATEST_SOURCE
        return parse_holder_rows(rows, source=source)
    breaker = resilience.get_breaker("eastmoney_datacenter")
    if not breaker.allow():
        raise resilience.CircuitOpenError(
            "eastmoney_datacenter circuit OPEN")
    try:
        datacenter.wait_turn()
        rows, _total = datacenter.fetch_report(
            "RPT_HOLDERNUM_DET", filt, page_size=100)
        source = HOLDER_SOURCE
        if not rows:
            datacenter.wait_turn()
            rows, _total = datacenter.fetch_report(
                "RPT_HOLDERNUMLATEST", filt, page_size=5)
            source = HOLDER_LATEST_SOURCE
    except Exception as e:
        breaker.record_failure(e)
        raise
    breaker.record_success()
    return parse_holder_rows(rows, source=source)


def _cached(cache, code, ttl, build, max_entries=CACHE_MAX_ENTRIES):
    """同键并发只构建一次，其余等待共享结果；不同键仍并发。

    构建失败时等待者一并释放：有过期缓存就带陈旧标签返回，
    没有就把同一异常抛给每个等待者。缓存有容量上限，超限
    淘汰最久未用的条目。"""
    flight_key = (id(cache), code)
    while True:
        with _lock:
            hit = cache.get(code)
            if hit and time.time() - hit[0] < ttl:
                cache[code] = cache.pop(code)  # 最近使用
                _cache_stats["hits"] += 1
                return {**hit[1], "cached": True}
            flight = _inflight.get(flight_key)
            if flight is None:
                flight = {"event": threading.Event(),
                          "data": None, "error": None}
                _inflight[flight_key] = flight
                _cache_stats["builds"] += 1
                break
            _cache_stats["coalesced"] += 1
        flight["event"].wait()
        if flight["data"] is not None:
            return {**flight["data"], "cached": True}
        if hit:
            e = flight["error"]
            return {**hit[1], "cached": True, "stale": True,
                    "error": f"{type(e).__name__}: {e}"[:200]}
        if flight["error"] is not None:
            raise flight["error"]
        # 构建者异常退出但没留结果时重试成为构建者，不死等。
    try:
        data = build()
    except Exception as e:  # noqa: BLE001 - labelled degradation
        flight["error"] = e
        if hit:
            return {**hit[1], "cached": True, "stale": True,
                    "error": f"{type(e).__name__}: {e}"[:200]}
        raise
    else:
        flight["data"] = data
        with _lock:
            cache.pop(code, None)
            cache[code] = (time.time(), data)
            while len(cache) > max(1, int(max_entries)):
                cache.pop(next(iter(cache)))
        return data
    finally:
        with _lock:
            if _inflight.get(flight_key) is flight:
                del _inflight[flight_key]
        flight["event"].set()


def cache_stats():
    with _lock:
        return {**_cache_stats,
                "holder_entries": len(_holder_cache),
                "report_entries": len(_report_cache),
                "max_entries": CACHE_MAX_ENTRIES}


def get_holder(code, fetcher=None):
    code = "".join(c for c in str(code) if c.isdigit())[-6:]
    try:
        return _cached(_holder_cache, code, HOLDER_TTL,
                       lambda: _fetch_holder(code, fetcher))
    except Exception as e:  # noqa: BLE001 - labelled missing
        return {"status": "source_down", "source": HOLDER_SOURCE,
                "cached": False, "stale": False, "fetched_at": _now(),
                "error": f"{type(e).__name__}: {e}"[:200],
                "latest": None, "previous": None, "change": None,
                "change_pct": None, "periods": 0,
                "note": "股东户数没取到数据（空缺），没有编数；"
                        "不进评分和护栏。"}


def report_list_url(code, today=None, page_size=10):
    today = today or datetime.now(TZ).date()
    begin = today - timedelta(days=2 * 365)
    params = {
        "pageNo": 1, "pageSize": page_size, "code": code,
        "industryCode": "*", "industry": "*", "rating": "*",
        "ratingChange": "*", "beginTime": begin.isoformat(),
        "endTime": today.isoformat(), "fields": "", "qType": 0,
        "orgCode": "", "rcode": "", "p": 1, "pageNum": 1,
    }
    return f"{REPORT_URL}?{urllib.parse.urlencode(params)}"


def parse_report_payload(payload):
    if isinstance(payload, str):
        text = payload.strip()
        if "(" in text and text.endswith(")"):
            text = text[text.index("(") + 1:-1]
        payload = json.loads(text)
    rows = (payload or {}).get("data") or []
    total = (payload or {}).get("hits")
    total = int(total) if isinstance(total, (int, float)) else len(rows)
    items = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        items.append({
            "publish_date": _date(_first(r, (
                "publishDate", "publish_date", "date"))),
            "org_name": str(_first(r, (
                "orgSName", "orgName", "org_name")) or ""),
            "rating": str(_first(r, (
                "emRatingName", "sRatingName", "rating")) or ""),
            "title": str(r.get("title") or ""),
            "forecast_eps": {
                "this_year": _n(r.get("predictThisYearEps")),
                "next_year": _n(r.get("predictNextYearEps")),
                "next_two_year": _n(r.get("predictNextTwoYearEps")),
            },
        })
    return {
        "status": "ok" if items else "no_data",
        "source": REPORT_SOURCE, "cached": False, "stale": False,
        "fetched_at": _now(), "error": None,
        "total": total, "shown": len(items), "items": items,
        "note": ("评级和盈利预测是机构观点，不是事实；"
                 "只展示，不进护栏和评分。"
                 + (f"近两年共{total}条，只显示最近{len(items)}条，"
                    f"其余{total - len(items)}条没显示。"
                    if total > len(items) else "")),
    }


def _fetch_reports(code, fetcher, today):
    url = report_list_url(code, today=today)
    if fetcher is not None:
        return parse_report_payload(fetcher(url))
    breaker = resilience.get_breaker("eastmoney_report")
    if not breaker.allow():
        raise resilience.CircuitOpenError("eastmoney_report circuit OPEN")
    try:
        datacenter.wait_turn()
        text = http_client.get_text(
            url, timeout=15, headers=REPORT_HEADERS)
        data = parse_report_payload(text)
    except Exception as e:
        breaker.record_failure(e)
        raise
    breaker.record_success()
    return data


def get_broker_reports(code, fetcher=None, today=None):
    code = "".join(c for c in str(code) if c.isdigit())[-6:]
    try:
        return _cached(_report_cache, code, REPORT_TTL,
                       lambda: _fetch_reports(code, fetcher, today))
    except Exception as e:  # noqa: BLE001 - labelled missing
        return {"status": "source_down", "source": REPORT_SOURCE,
                "cached": False, "stale": False, "fetched_at": _now(),
                "error": f"{type(e).__name__}: {e}"[:200],
                "total": None, "shown": 0, "items": [],
                "note": "券商研报没取到数据（空缺），没有编数；"
                        "不进护栏和评分。"}


def get_stock_evidence(code, holder_fetcher=None, report_fetcher=None,
                       today=None):
    """Serial legs (holder, then reports): each new Eastmoney
    request waits its turn; each leg fails independently."""
    code = "".join(c for c in str(code) if c.isdigit())[-6:]
    holder = get_holder(code, fetcher=holder_fetcher)
    reports = get_broker_reports(code, fetcher=report_fetcher,
                                 today=today)
    return {"code": code, "holder": holder,
            "broker_reports": reports,
            "disclaimer": "股东户数和券商研报只作展示参考，"
                          "不进评分和护栏；缺数据明示空缺，不编数。"}


def reset_caches_for_tests():
    with _lock:
        _holder_cache.clear()
        _report_cache.clear()
        _inflight.clear()
        _cache_stats.update(hits=0, coalesced=0, builds=0)
