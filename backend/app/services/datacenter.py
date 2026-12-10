"""Eastmoney datacenter shared fetcher + board mapping + batch finance.

Verified live 2026-12-07: report filters use single-quoted dates,
``SECURITY_CODE in ("600519","000001")`` batch filters work, and the
appointment report carries BOARD_NAME/BOARD_CODE per stock (used as the
industry-board mapping; it is Eastmoney's board classification, not an
official CSRC industry table).
"""
import json
import threading
import time
import urllib.parse
from datetime import date, timedelta

URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
HEADERS = {"User-Agent": "Mozilla/5.0",
           "Referer": "https://data.eastmoney.com/"}
_lock = threading.Lock()
# Gate for newly added Eastmoney requests (holder counts, broker
# reports, per-stock pledge/unlock): serial, at least 1s apart.
# Existing bulk datacenter traffic keeps its own bounded shape.
_gate_lock = threading.Lock()
_gate_last = 0.0


def wait_turn(min_interval=1.0):
    global _gate_last
    with _gate_lock:
        now = time.monotonic()
        delay = min_interval - (now - _gate_last)
        if _gate_last and delay > 0:
            time.sleep(delay)
        _gate_last = time.monotonic()
_board_cache = {"at": 0.0, "mapping": {}, "report_date": None, "error": None}
_fin_cache = {}
BOARD_TTL = 7 * 86400
FIN_TTL = 3600
FIN_CACHE_MAX_ENTRIES = 64  # 批量财报缓存容量上限


def fetch_report(report, filt="", sort="", sort_type=1, page=1,
                 page_size=100, columns="ALL"):
    q = {"reportName": report, "columns": columns, "pageNumber": page,
         "pageSize": page_size, "source": "WEB", "client": "WEB"}
    if filt:
        q["filter"] = filt
    if sort:
        q.update(sortColumns=sort, sortTypes=sort_type)
    from .. import http_client
    data = None
    for attempt in range(3):
        data = json.loads(http_client.get_text(
            f"{URL}?{urllib.parse.urlencode(q)}", timeout=25,
            headers=HEADERS))
        if data.get("success") or str(data.get("code")) != "9701":
            break
        time.sleep(1.0 + attempt)  # 服务器繁忙: bounded retry
    if not data.get("success"):
        if str(data.get("code")) == "9201":
            # Empty result (e.g. no unlock rows for this stock in
            # the window) is a real answer, not a source failure.
            return [], 0
        raise RuntimeError(
            f"{report}: {data.get('code')} {data.get('message')}")
    result = data.get("result") or {}
    return result.get("data") or [], result.get("count") or 0


def fetch_all(report, filt="", sort="", sort_type=1, page_size=1000,
              max_pages=8, columns="ALL"):
    rows, count = fetch_report(report, filt, sort, sort_type, 1,
                               page_size, columns)
    page = 2
    while len(rows) < count and page <= max_pages:
        more, _ = fetch_report(report, filt, sort, sort_type, page,
                               page_size, columns)
        if not more:
            break
        rows.extend(more)
        page += 1
    return rows, count


def _quarter_ends(today, n=6):
    ends = []
    year, month = today.year, today.month
    for _ in range(n + 4):
        q_month = ((month - 1) // 3) * 3
        if q_month == 0:
            year, q_month = year - 1, 12
        ends.append(date(year, q_month,
                         {3: 31, 6: 30, 9: 30, 12: 31}[q_month]))
        month = q_month
    out = []
    for d in ends:
        if d < today and d not in out:
            out.append(d)
    return out[:n]


def board_mapping(force=False, today=None):
    """code -> {board_name, board_code} from appointment report.

    Returns (mapping, meta). Failure returns ({}, meta with error) so
    callers label 行业归属无数据 instead of guessing.
    """
    today = today or date.today()
    with _lock:
        if (not force and _board_cache["mapping"]
                and time.time() - _board_cache["at"] < BOARD_TTL):
            return _board_cache["mapping"], {
                "ok": True, "report_date": _board_cache["report_date"],
                "count": len(_board_cache["mapping"]), "cached": True,
                "source": "东方财富预约披露表 BOARD_NAME"}
    last_error = None
    for end in _quarter_ends(today):
        try:
            rows, count = fetch_all(
                "RPT_PUBLIC_BS_APPOIN",
                f"(REPORT_DATE='{end.isoformat()}')",
                columns="SECURITY_CODE,BOARD_NAME,BOARD_CODE,"
                        "NEW_BOARD_CODE,REPORT_DATE",
                page_size=1000, max_pages=14)
        except Exception as exc:  # noqa: BLE001 - labelled degradation
            last_error = f"{type(exc).__name__}: {exc}"[:200]
            continue
        mapping = {}
        for row in rows:
            code = str(row.get("SECURITY_CODE") or "")
            if code and row.get("BOARD_NAME"):
                mapping[code] = {
                    "board_name": row["BOARD_NAME"],
                    "board_code": row.get("NEW_BOARD_CODE")
                    or row.get("BOARD_CODE")}
        if len(mapping) >= 1000:
            with _lock:
                _board_cache.update(at=time.time(), mapping=mapping,
                                    report_date=end.isoformat(),
                                    error=None)
            return mapping, {"ok": True, "report_date": end.isoformat(),
                             "count": len(mapping), "total": count,
                             "cached": False,
                             "source": "东方财富预约披露表 BOARD_NAME"}
        last_error = f"{end} 映射仅{len(mapping)}只"
    return {}, {"ok": False, "error": last_error or "无数据",
                "source": "东方财富预约披露表 BOARD_NAME"}


def _n(v):
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


MAIN_COLUMNS = (
    "SECURITY_CODE,SECURITY_NAME_ABBR,REPORT_DATE,REPORT_DATE_NAME,"
    "NOTICE_DATE,EPSJB,BPS,TOTALOPERATEREVE,PARENTNETPROFIT,"
    "KCFJCXSYJLR,TOTALOPERATEREVETZ,PARENTNETPROFITTZ,KCFJCXSYJLRTZ,"
    "ROEJQ,XSJLL,XSMLL,ZCFZL,MGJYXJJE")
BALANCE_COLUMNS = (
    "SECURITY_CODE,REPORT_DATE,NOTICE_DATE,GOODWILL,TOTAL_PARENT_EQUITY,"
    "MONETARYFUNDS,SHORT_LOAN,LONG_LOAN,ACCOUNTS_RECE,INVENTORY,"
    "TOTAL_ASSETS,TOTAL_LIABILITIES")
CASH_COLUMNS = "SECURITY_CODE,REPORT_DATE,NOTICE_DATE,NETCASH_OPERATE"


def _latest_by_code(rows, as_of=None):
    out = {}
    for row in rows:  # sorted REPORT_DATE desc
        code = str(row.get("SECURITY_CODE") or "")
        if not code or code in out:
            continue
        notice = str(row.get("NOTICE_DATE") or "")[:10]
        if as_of and (not notice or notice > str(as_of)[:10]):
            continue
        out[code] = row
    return out


def financial_summaries(codes, as_of=None, with_balance=False):
    """Batch latest disclosed financial summary per code.

    Returns (summaries, meta). Codes with no disclosed report at/before
    as_of are absent from summaries (caller counts them as 缺数据).
    """
    codes = [str(c) for c in dict.fromkeys(codes or []) if c]
    if not codes:
        return {}, {"ok": True, "requested": 0, "found": 0}
    key = (tuple(sorted(codes)), str(as_of)[:10] if as_of else "",
           bool(with_balance))
    with _lock:
        hit = _fin_cache.get(key)
        if hit and time.time() - hit[0] < FIN_TTL:
            _fin_cache[key] = _fin_cache.pop(key)  # 最近使用
            return hit[1], {**hit[2], "cached": True}
    summaries, errors = {}, []
    since = ((date.fromisoformat(str(as_of)[:10]) if as_of
              else date.today()) - timedelta(days=3 * 366)).isoformat()
    for i in range(0, len(codes), 20):
        chunk = codes[i:i + 20]
        in_list = ",".join(f'"{c}"' for c in chunk)
        try:
            main_rows, _ = fetch_all(
                "RPT_F10_FINANCE_MAINFINADATA",
                f"(SECURITY_CODE in ({in_list}))"
                f"(REPORT_DATE>='{since}')",
                sort="REPORT_DATE", sort_type=-1, page_size=50,
                max_pages=12, columns=MAIN_COLUMNS)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{type(exc).__name__}: {exc}"[:160])
            continue
        latest = _latest_by_code(main_rows, as_of)
        balance, cash = {}, {}
        if with_balance:
            for report, cols, target in (
                    ("RPT_F10_FINANCE_GBALANCE", BALANCE_COLUMNS, balance),
                    ("RPT_F10_FINANCE_GCASHFLOW", CASH_COLUMNS, cash)):
                try:
                    rows, _ = fetch_all(
                        report,
                        f"(SECURITY_CODE in ({in_list}))"
                        f"(REPORT_DATE>='{since}')",
                        sort="REPORT_DATE", sort_type=-1, page_size=1000,
                        max_pages=4, columns=cols)
                    target.update(_latest_by_code(rows, as_of))
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"{report}: {exc}"[:160])
        for code, row in latest.items():
            bal = balance.get(code) or {}
            same_period = (str(bal.get("REPORT_DATE") or "")[:10]
                           == str(row.get("REPORT_DATE") or "")[:10])
            cash_row = cash.get(code) or {}
            cash_same = (str(cash_row.get("REPORT_DATE") or "")[:10]
                         == str(row.get("REPORT_DATE") or "")[:10])
            equity = _n(bal.get("TOTAL_PARENT_EQUITY")) if same_period else None
            goodwill = _n(bal.get("GOODWILL")) if same_period else None
            summaries[code] = {
                "code": code,
                "report_date": str(row.get("REPORT_DATE") or "")[:10],
                "report_name": row.get("REPORT_DATE_NAME"),
                "notice_date": str(row.get("NOTICE_DATE") or "")[:10],
                "eps": _n(row.get("EPSJB")), "bps": _n(row.get("BPS")),
                "revenue": _n(row.get("TOTALOPERATEREVE")),
                "net_profit": _n(row.get("PARENTNETPROFIT")),
                "deducted_profit": _n(row.get("KCFJCXSYJLR")),
                "revenue_growth_pct": _n(row.get("TOTALOPERATEREVETZ")),
                "net_profit_growth_pct": _n(row.get("PARENTNETPROFITTZ")),
                "deducted_growth_pct": _n(row.get("KCFJCXSYJLRTZ")),
                "roe_pct": _n(row.get("ROEJQ")),
                "net_margin_pct": _n(row.get("XSJLL")),
                "gross_margin_pct": _n(row.get("XSMLL")),
                "debt_ratio_pct": _n(row.get("ZCFZL")),
                "ocf_per_share": _n(row.get("MGJYXJJE")),
                "ocf": (_n(cash_row.get("NETCASH_OPERATE"))
                        if cash_same else None),
                # GOODWILL null on a fetched balance sheet = none.
                "goodwill_ratio_pct": (
                    round((goodwill or 0) / equity * 100, 2)
                    if same_period and equity else None),
                "cash_and_loans": (
                    {"money": _n(bal.get("MONETARYFUNDS")),
                     "short_loan": _n(bal.get("SHORT_LOAN")),
                     "long_loan": _n(bal.get("LONG_LOAN")),
                     "total_assets": _n(bal.get("TOTAL_ASSETS"))}
                    if same_period else None),
                "source": "东方财富F10主要财务指标(批量)",
            }
    meta = {"ok": not errors, "requested": len(codes),
            "found": len(summaries), "errors": errors,
            "as_of": str(as_of)[:10] if as_of else None}
    with _lock:
        _fin_cache.pop(key, None)
        _fin_cache[key] = (time.time(), summaries, meta)
        while len(_fin_cache) > FIN_CACHE_MAX_ENTRIES:
            _fin_cache.pop(next(iter(_fin_cache)))
    return summaries, meta


def financial_history(code, years=6):
    """All disclosed main-finance rows for one code (valuation PE/PB)."""
    since = (date.today() - timedelta(days=years * 366)).isoformat()
    rows, _ = fetch_all(
        "RPT_F10_FINANCE_MAINFINADATA",
        f'(SECURITY_CODE="{code}")(REPORT_DATE>=\'{since}\')',
        sort="REPORT_DATE", sort_type=1, page_size=50, max_pages=4,
        columns=MAIN_COLUMNS)
    return rows
