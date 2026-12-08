"""事件风险日历: unified timeline from Eastmoney datacenter reports.

Each category fetches independently: ok / no_data / source_down with
source + error, never silently dropped. Pledge and margin are latest
disclosed snapshots (labelled as such), not future events. Verified
live 2026-12-07 report names/fields (see datacenter.py).
"""
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from . import datacenter

_cache = {}
_lock = threading.Lock()
TTL = 3600
CATEGORIES = {
    "earnings": "财报预约披露", "unlock": "限售解禁",
    "dividend": "分红除权", "holder": "股东增减持",
    "pledge": "股权质押", "margin": "融资融券",
}


def _d(v):
    return str(v or "")[:10]


def _n(v):
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def _in_filter(codes, field="SECURITY_CODE"):
    if not codes:
        return ""
    return f"({field} in ({','.join(chr(34) + c + chr(34) for c in codes)}))"


def _event(cat, day, code, name, title, detail, risk, source):
    return {"category": cat, "category_label": CATEGORIES[cat],
            "date": day, "code": code or "", "name": name or "",
            "title": title, "detail": detail, "risk": risk,
            "source": source}


def fetch_calendar(days=30, codes=None, today=None, cap=300):
    """codes=None -> 全市场重点（每类按重要性截断并标注总数）；
    codes list -> 只看这些股票（自选过滤只是展示，不改推送规则）。"""
    today = today or date.today()
    days = max(1, min(int(days), 180))
    codes = [str(c) for c in codes] if codes else None
    key = (days, tuple(sorted(codes)) if codes else None,
           today.isoformat())
    with _lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < TTL:
            return {**hit[1], "cached": True}
    end = today + timedelta(days=days)
    events, status = [], {}

    def run(cat, fn):
        # Pure per-category fetch; merging happens in the caller in
        # fixed category order so parallel completion order cannot
        # change the result.
        try:
            rows, total, note = fn()
            return rows, {"status": "ok" if rows else "no_data",
                          "label": CATEGORIES[cat], "count": len(rows),
                          "total": total, "note": note, "error": None}
        except Exception as exc:  # noqa: BLE001 - per-source isolation
            return [], {"status": "source_down",
                        "label": CATEGORIES[cat], "count": 0,
                        "total": None, "note": "数据源不可用，无数据",
                        "error": f"{type(exc).__name__}: {exc}"[:200]}

    def earnings():
        filt = (f"(APPOINT_PUBLISH_DATE>='{today}')"
                f"(APPOINT_PUBLISH_DATE<='{end}')(IS_PUBLISH='0')"
                + _in_filter(codes))
        rows, total = datacenter.fetch_all(
            "RPT_PUBLIC_BS_APPOIN", filt, sort="APPOINT_PUBLISH_DATE",
            page_size=1000, max_pages=3 if codes else 2)
        out = [_event("earnings", _d(r.get("APPOINT_PUBLISH_DATE")),
                      r.get("SECURITY_CODE"), r.get("SECURITY_NAME_ABBR"),
                      f"{r.get('REPORT_TYPE_NAME') or '财报'}预约披露",
                      ("预约日变更：" + str(r.get("APPOINT_CHANGE"))
                       if r.get("APPOINT_CHANGE") else "按预约日披露"),
                      "中" if r.get("APPOINT_CHANGE") == "延后" else "低",
                      "东方财富预约披露表")
               for r in rows[:cap]]
        return out, total, "未来预约披露日；延后变更标中风险"

    def unlock():
        filt = (f"(FREE_DATE>='{today}')(FREE_DATE<='{end}')"
                + _in_filter(codes))
        rows, total = datacenter.fetch_all(
            "RPT_LIFT_STAGE", filt, sort="FREE_DATE",
            page_size=1000, max_pages=3)
        if not codes:
            rows.sort(key=lambda r: -(_n(r.get("LIFT_MARKET_CAP")) or 0))
        out = []
        for r in rows[:cap]:
            cap_yi = (_n(r.get("LIFT_MARKET_CAP")) or 0) / 1e4
            # FREE_RATIO is share of float shares; TOTAL_RATIO is
            # share of total share capital. Do not swap them.
            ratio = (_n(r.get("FREE_RATIO")) or 0) * 100
            total_ratio = _n(r.get("TOTAL_RATIO"))
            ratio_text = f"占流通股{ratio:.1f}%"
            if total_ratio is not None:
                ratio_text += f"，占总股本{total_ratio * 100:.1f}%"
            out.append(_event(
                "unlock", _d(r.get("FREE_DATE")), r.get("SECURITY_CODE"),
                r.get("SECURITY_NAME_ABBR"),
                f"解禁{cap_yi:.1f}亿元（{ratio_text}）",
                f"{r.get('FREE_SHARES_TYPE') or ''}；"
                f"解禁股数{(_n(r.get('CURRENT_FREE_SHARES')) or 0):.0f}万股",
                "高" if ratio >= 10 or cap_yi >= 50 else
                "中" if ratio >= 3 or cap_yi >= 10 else "低",
                "东方财富限售解禁表"))
        return out, total, ("解禁市值万元转亿元；比例分占流通股和"
                            "占总股本两口径；全市场按市值截断")

    def dividend():
        filt = (f"(EX_DIVIDEND_DATE>='{today}')"
                f"(EX_DIVIDEND_DATE<='{end}')" + _in_filter(codes))
        rows, total = datacenter.fetch_all(
            "RPT_SHAREBONUS_DET", filt, sort="EX_DIVIDEND_DATE",
            page_size=1000, max_pages=3)
        out = [_event("dividend", _d(r.get("EX_DIVIDEND_DATE")),
                      r.get("SECURITY_CODE"), r.get("SECURITY_NAME_ABBR"),
                      f"除权除息：{r.get('IMPL_PLAN_PROFILE') or '分红方案'}",
                      f"股权登记日{_d(r.get('EQUITY_RECORD_DATE')) or '无数据'}；"
                      f"进度{r.get('ASSIGN_PROGRESS') or '无数据'}",
                      "低", "东方财富分红送配表")
               for r in rows[:cap]]
        return out, total, "未来除权除息日"

    def holder():
        since = today - timedelta(days=30)
        filt = (f"(NOTICE_DATE>='{since}')(NOTICE_DATE<='{today}')"
                + _in_filter(codes))
        rows, total = datacenter.fetch_all(
            "RPT_SHARE_HOLDER_INCREASE", filt, sort="NOTICE_DATE",
            sort_type=-1, page_size=1000, max_pages=3)
        if not codes:
            rows.sort(key=lambda r: -abs(_n(r.get("CHANGE_RATE")) or 0))
        out = []
        for r in rows[:cap]:
            direction = r.get("DIRECTION") or ""
            out.append(_event(
                "holder", _d(r.get("NOTICE_DATE")), r.get("SECURITY_CODE"),
                r.get("SECURITY_NAME_ABBR"),
                f"股东{direction}{abs(_n(r.get('CHANGE_NUM')) or 0):.0f}万股"
                f"（占总股本{abs(_n(r.get('CHANGE_RATE')) or 0):.2f}%）",
                f"{r.get('HOLDER_NAME') or ''}；变动期"
                f"{_d(r.get('START_DATE'))}至{_d(r.get('END_DATE'))}",
                "高" if direction == "减持"
                and abs(_n(r.get("CHANGE_RATE")) or 0) >= 1 else
                "中" if direction == "减持" else "低",
                "东方财富股东增减持表"))
        return out, total, "近30日已披露变动（非未来计划）；全市场按比例截断"

    def pledge():
        since = today - timedelta(days=21)
        filt = f"(TRADE_DATE>='{since}')" + _in_filter(codes)
        if not codes:
            filt += "(PLEDGE_RATIO>=30)"
        rows, total = datacenter.fetch_all(
            "RPT_CSDC_LIST", filt, sort="PLEDGE_RATIO", sort_type=-1,
            page_size=1000, max_pages=3)
        latest = {}
        for r in rows:
            code = str(r.get("SECURITY_CODE") or "")
            if code not in latest or _d(r.get("TRADE_DATE")) > _d(
                    latest[code].get("TRADE_DATE")):
                latest[code] = r
        rows = sorted(latest.values(),
                      key=lambda r: -(_n(r.get("PLEDGE_RATIO")) or 0))
        out = [_event("pledge", _d(r.get("TRADE_DATE")),
                      r.get("SECURITY_CODE"), r.get("SECURITY_NAME_ABBR"),
                      f"质押比例{_n(r.get('PLEDGE_RATIO')):.1f}%（最新披露快照）",
                      f"质押市值{(_n(r.get('PLEDGE_MARKET_CAP')) or 0) / 1e4:.1f}亿元；"
                      f"{r.get('PLEDGE_DEAL_NUM') or 0}笔",
                      "高" if (_n(r.get("PLEDGE_RATIO")) or 0) >= 50 else
                      "中" if (_n(r.get("PLEDGE_RATIO")) or 0) >= 30
                      else "低",
                      "东方财富股权质押表")
               for r in rows[:cap]]
        return out, total, ("最新质押比例快照（非未来到期事件）；"
                            "全市场只列比例≥30%")

    def margin():
        probe, _ = datacenter.fetch_report(
            "RPTA_WEB_RZRQ_GGMX", sort="DATE", sort_type=-1, page_size=1)
        if not probe:
            return [], 0, "无数据"
        latest_day = _d(probe[0].get("DATE"))
        filt = f"(DATE='{latest_day}')" + _in_filter(codes, "SCODE")
        rows, total = datacenter.fetch_all(
            "RPTA_WEB_RZRQ_GGMX", filt, sort="RZJME", sort_type=1,
            page_size=1000, max_pages=3 if codes else 2)
        if not codes:
            rows = [r for r in rows
                    if abs(_n(r.get("RZJME")) or 0) >= 1e8]
            rows.sort(key=lambda r: _n(r.get("RZJME")) or 0)
        out = []
        for r in rows[:cap]:
            net_yi = (_n(r.get("RZJME")) or 0) / 1e8
            bal_yi = (_n(r.get("RZYE")) or 0) / 1e8
            out.append(_event(
                "margin", latest_day, r.get("SCODE"), r.get("SECNAME"),
                f"融资净{'买入' if net_yi >= 0 else '偿还'}"
                f"{abs(net_yi):.2f}亿元（余额{bal_yi:.1f}亿）",
                f"融资余额占流通市值"
                f"{(_n(r.get('RZYEZB')) or 0):.2f}%"
                if r.get("RZYEZB") is not None else "占比无数据",
                "中" if net_yi <= -1 else "低",
                "东方财富融资融券明细表"))
        return out, total, ("最新披露日快照（T+1披露，非未来事件）；"
                            "全市场只列净变动≥1亿元")

    # Six independent categories in parallel (capped at 3 workers:
    # same Eastmoney host, no need to burst it). Sequential cold
    # fetch measured ~14s; parallel is bounded by the slowest legs.
    categories = (("earnings", earnings), ("unlock", unlock),
                  ("dividend", dividend), ("holder", holder),
                  ("pledge", pledge), ("margin", margin))
    with ThreadPoolExecutor(max_workers=3) as ex:
        futures = {cat: ex.submit(run, cat, fn)
                   for cat, fn in categories}
        for cat, _fn in categories:
            rows, cat_status = futures[cat].result()
            events.extend(rows)
            status[cat] = cat_status
    events.sort(key=lambda e: (e["date"], e["category"]))
    result = {
        "days": days, "from": today.isoformat(), "to": end.isoformat(),
        "scope": "watchlist" if codes else "market",
        "codes": codes, "events": events, "categories": status,
        "basis": "财报预约/解禁/分红为未来日期；增减持为近30日已披露；"
                 "质押/两融为最新披露快照，均已标注；取不到的类别"
                 "标source_down/no_data，不静默消失；自选过滤只是展示，"
                 "不改变只推自选规则",
        "cached": False}
    with _lock:
        _cache[key] = (time.time(), result)
    return result
