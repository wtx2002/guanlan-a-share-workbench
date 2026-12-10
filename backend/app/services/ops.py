"""运营层接口（turn32 合并适配）：系统自检 + 自选推送摘要。

- selftest：数据库 / 行情新鲜度 / 采集器 / 数据源状态汇总，
  供每小时自检调用；非采集时段行情不新鲜不算故障（明说原因）。
- digest：只含自选的异动 + 新闻催化摘要（自选为空则全空，
  绝不回退成全市场）；传闻未证实不作催化；附窗口内触发的
  自选价格预警。只提醒不下单。
"""
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from .. import database, resilience
from . import alerts as alert_svc
from . import knowledge as kb
from . import trading_calendar

TZ = ZoneInfo("Asia/Shanghai")
FRESH_SECS = 180


def _now_iso(ts=None):
    return datetime.fromtimestamp(ts or time.time(), TZ).isoformat()


def _parse_iso(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ)
    return dt.timestamp()


def selftest(state, now_ts=None):
    now_ts = now_ts or time.time()
    checks = []

    try:
        counts = database.table_counts()
        missing = [k for k, v in counts.items() if v < 0]
        checks.append({
            "name": "database", "ok": not missing,
            "detail": ("缺表：" + "、".join(missing) if missing else
                       f"行情事件 {counts['anomaly_events']} 条 · "
                       f"新闻 {counts['news_events']} 条 · "
                       f"自选 {counts['watchlist']} 只 · "
                       f"价格预警 {counts['price_alerts']} 条"),
            "counts": counts})
    except Exception as e:
        checks.append({"name": "database", "ok": False,
                       "detail": f"{type(e).__name__}: {e}", "counts": {}})

    # 新鲜度看源报价时间，不看本地采集时间：刚采集到昨天的
    # 报价仍是陈旧行情。是否应有新鲜报价按交易时段判定，
    # 不能看本 worker 是否采集——只读 worker 盘中拿到昨天
    # 的报价同样是采集停摆/源数据陈旧，不能假绿。
    now_dt = datetime.fromtimestamp(now_ts, TZ)
    secs = now_dt.hour * 3600 + now_dt.minute * 60 + now_dt.second
    in_window = (trading_calendar.is_trading_day(now_dt)
                 and (9 * 3600 + 1800 <= secs <= 11 * 3600 + 1920
                      or 13 * 3600 <= secs <= 15 * 3600 + 120))
    expect_fresh = bool(state.collecting or in_window)
    quote_ts = _parse_iso(getattr(state, "quote_time", None))
    if quote_ts is None:
        checks.append({
            "name": "quotes_freshness", "ok": not expect_fresh,
            "detail": ("源报价时间未知（空缺），新鲜度无法确认"
                       if expect_fresh else
                       "无行情快照（非采集时段，正常）"),
            "age_secs": None, "expect_fresh": expect_fresh,
            "stock_count": len(state.stocks),
            "quote_time": getattr(state, "quote_time", None),
            "collected_at": getattr(state, "collected_at", None)
            or state.updated_at})
    else:
        age = max(0, int(now_ts - quote_ts))
        fresh = age <= FRESH_SECS
        checks.append({
            "name": "quotes_freshness",
            "ok": fresh or not expect_fresh,
            "detail": f"源报价 {age} 秒前 · {state.quote_time}"
                      + ("" if fresh or expect_fresh
                         else "（非采集时段，正常）"),
            "age_secs": age, "expect_fresh": expect_fresh,
            "stock_count": len(state.stocks),
            "quote_time": state.quote_time,
            "collected_at": getattr(state, "collected_at", None)
            or state.updated_at})

    role = state.collector_role
    checks.append({
        "name": "collector", "ok": role in ("collector", "readonly"),
        "detail": {"collector": "本 worker 采集" +
                   ("中" if state.collecting else "（非交易时段待机）"),
                   "readonly": "只读 worker（另一 worker 采集）",
                   "disabled": "采集已禁用"}.get(role, role),
        "role": role, "collecting": bool(state.collecting)})

    try:
        rows = database.health_rows()
        unhealthy = [r for r in rows if not r["ok"]]
        checks.append({
            "name": "sources", "ok": not unhealthy,
            "detail": ("全部正常" if not unhealthy else
                       f"{len(unhealthy)} 个数据源异常："
                       + "、".join(r["source"] for r in unhealthy)),
            "items": rows,
            "breakers": resilience.all_breaker_snapshots()})
    except Exception as e:
        checks.append({"name": "sources", "ok": False,
                       "detail": f"{type(e).__name__}: {e}", "items": []})

    try:
        total = len(kb.load_kb()["entries"])
        checks.append({"name": "knowledge", "ok": total > 0,
                       "detail": f"知识库 {total} 条", "entries": total})
    except Exception as e:
        checks.append({"name": "knowledge", "ok": False,
                       "detail": f"{type(e).__name__}: {e}", "entries": 0})

    # Degraded breakers surface as warnings, not a hard failure.
    # The tiered gate (live/ready/fresh) is additive in the body;
    # the HTTP status decision lives in api/system.py: database
    # unavailable -> 503 so Docker/CI smoke (curl -f) fails, other
    # degradations stay 200 diagnostics for the sources page.
    source_resilience = resilience.default_registry.selftest_report()
    return {"ok": all(c["ok"] for c in checks),
            "checked_at": _now_iso(now_ts), "checks": checks,
            "gate": _gate_from_checks(checks, state),
            "source_resilience": source_resilience,
            "warnings": source_resilience["warnings"]}


def _gate_from_checks(checks, state):
    """Release gate tiers, judged separately (2026-12-10):

    - live: the process answered at all (this code running).
    - ready: the app is usable -- database check passes. A dead
      database blocks release (endpoints answer 503).
    - fresh: source quotes are fresh. Only required when fresh
      quotes are expected (trading window / collecting); off-hours
      and holidays never fail for lack of a new quote. A worker
      whose collector is explicitly disabled (GUANLAN_NO_COLLECT,
      e.g. CI smoke) does not collect, so freshness is reported
      truthfully but not required -- the waiver is stated, not
      hidden. Readonly/collector workers intraday with stale or
      unknown quote time do block.
    Sources/knowledge/collector degradations stay visible in
    checks/warnings but do not block: an external source outage
    must not wedge a deploy of a working app.
    """
    by_name = {c["name"]: c for c in checks}
    ready = bool(by_name.get("database", {}).get("ok"))
    quotes = by_name.get("quotes_freshness", {})
    fresh = bool(quotes.get("ok"))
    role = getattr(state, "collector_role", None)
    fresh_required = bool(quotes.get("expect_fresh")) \
        and role != "disabled"
    blocking = []
    if not ready:
        blocking.append("database")
    if fresh_required and not fresh:
        blocking.append("quotes_freshness")
    return {"ok": not blocking, "live": True, "ready": ready,
            "fresh": fresh, "fresh_required": fresh_required,
            "collector_role": role, "blocking": blocking,
            "fresh_waiver": ("采集已禁用（GUANLAN_NO_COLLECT），"
                             "行情新鲜度只报告不作门禁"
                             if role == "disabled"
                             and quotes.get("expect_fresh") else None)}


def release_gate(state, now_ts=None):
    """Full gate payload for /system/gate and /system/ready."""
    result = selftest(state, now_ts=now_ts)
    return {**result["gate"], "checked_at": result["checked_at"],
            "selftest_ok": result["ok"], "checks": result["checks"],
            "warnings": result["warnings"]}


def push_digest(state, minutes=30, limit=10, now_ts=None):
    """自选异动 + 新闻催化摘要；只含自选，自选为空则全空。"""
    now_ts = int(now_ts or time.time())
    since = now_ts - minutes * 60
    watch = database.list_watchlist()
    watch_codes = {w["code"] for w in watch}

    anomalies, news, triggered = [], [], []
    if watch_codes:
        anomalies = [a for a in database.recent_events_since(
            "anomaly_events", since, limit=500)
            if a.get("code") in watch_codes][:limit]
        for item in database.recent_events_since(
                "news_events", since, limit=500):
            from .symbols import linked_stock_codes
            related = linked_stock_codes(item) & watch_codes
            if not related:
                continue
            # 传闻未证实不作催化（既定规则）；低分不进摘要。
            if item.get("credibility") == "rumor_unverified":
                continue
            if (item.get("score") or 0) < 4:
                continue
            news.append({
                "source": item.get("source"),
                "credibility": item.get("credibility"),
                "score": item.get("score"), "time": item.get("time"),
                "text": item.get("text"),
                "stocks": related})
            if len(news) >= limit:
                break
        with state.lock:
            stocks = dict(state.stocks)
        alert_svc.evaluate(stocks, now_ts=now_ts)
        triggered = alert_svc.triggered_since(
            since, stocks=stocks, codes=watch_codes)

    if not watch:
        summary = "自选为空，无推送内容（摘要只含自选）"
    else:
        summary = (f"近 {minutes} 分钟：自选异动 {len(anomalies)} 条，"
                   f"新闻催化 {len(news)} 条（自选 {len(watch)} 只）")
        if triggered:
            summary += f"；价格预警触发 {len(triggered)} 条（只提醒不下单）"
    return {"generated_at": _now_iso(now_ts), "window_minutes": minutes,
            "watchlist_count": len(watch),
            "watchlist": [{"symbol": w["symbol"], "code": w["code"],
                           "name": w["name"]} for w in watch],
            "anomalies": anomalies, "news": news, "alerts": triggered,
            "summary": summary}
