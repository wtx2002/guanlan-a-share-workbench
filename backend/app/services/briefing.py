"""09:10 pre-open / 15:10 post-close briefings with lock-and-verify.

Generation freezes a snapshot payload (indices, breadth, turnover,
watchlist moves, anomalies, news catalysts, risk notes) into the
briefings table together with the SHA-256 of its canonical JSON.
That is the 09:15 lock mechanism: the record is written once
(UNIQUE(date, kind), never updated except the pushed flag) and any
later read can recompute the hash to prove the content was not
edited after the fact -- no hindsight rewriting of the morning
call. Missing data is stated as 无数据, never invented; rumor
items keep their unverified label, clarifications are not spun
as positives (same evidence rules as the rest of 观澜).

Scheduling lives in the collector (briefing loop); this module is
pure build/store/verify plus the due-check so it is unit-testable
without threads or network. Push goes through services.webhook
(default unconfigured = zero requests; the briefing is still
generated and locked locally).
"""
import hashlib
import json
import logging
from datetime import datetime
from datetime import time as dtime
from zoneinfo import ZoneInfo

from .. import database
from . import trading_calendar, webhook

logger = logging.getLogger(__name__)
TZ = ZoneInfo("Asia/Shanghai")

# kind -> scheduled local time (trading days only)
SCHEDULE = {"preopen": dtime(9, 10), "postclose": dtime(15, 10)}
LABELS = {"preopen": "盘前简报", "postclose": "盘后简报"}
# A briefing may still be generated this long after its slot
# (collector restart mid-morning); later than that it is stale
# and skipped rather than backdated.
GRACE_MINUTES = 120
_DOWN_KINDS = ("new_limit_down", "plunge", "volume_plunge_down",
               "broken_board")


def canonical_json(payload):
    return json.dumps(payload, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), default=str)


def content_hash(payload):
    return hashlib.sha256(
        canonical_json(payload).encode("utf-8")).hexdigest()


def verify(record):
    """Recompute the hash over the stored payload."""
    if not record or record.get("payload") is None:
        return False
    return content_hash(record["payload"]) == \
        record.get("content_hash")


def due_kinds(now=None):
    """Briefing kinds whose slot has passed today (trading day,
    within grace) and that are not yet locked in the DB."""
    now = now or datetime.now(TZ)
    if not trading_calendar.is_trading_day(now):
        return []
    due = []
    for kind, slot in SCHEDULE.items():
        start = datetime.combine(now.date(), slot, tzinfo=TZ)
        delta_min = (now - start).total_seconds() / 60
        if 0 <= delta_min <= GRACE_MINUTES and \
                database.get_briefing_by_day(
                    now.date().isoformat(), kind) is None:
            due.append(kind)
    return due


def _fmt_amount(value):
    try:
        return f"{float(value) / 1e8:.0f}亿"
    except (TypeError, ValueError):
        return "无数据"


def build_payload(state, kind, now=None):
    """Snapshot payload from live state + DB. Read-only."""
    now = now or datetime.now(TZ)
    with state.lock:
        indices = [dict(i) for i in state.indices]
        summary = state.summary()
        stocks = dict(state.stocks)
        anomalies = list(state.anomalies[:10])
        news = list(state.news[:10])
        quote_time = state.quote_time
        updated_at = state.updated_at
    watchlist = []
    for item in database.list_watchlist():
        quote = stocks.get(item["code"]) or {}
        watchlist.append({
            "symbol": item["symbol"], "code": item["code"],
            "name": item.get("name") or quote.get("name") or "",
            "price": quote.get("price"),
            "pct": quote.get("pct"),
            "amount": quote.get("amount"),
            "data_status": "ok" if quote else "无实时行情"})
    risk_notes = []
    for a in [x for x in anomalies
              if x.get("kind") in _DOWN_KINDS][:5]:
        risk_notes.append(
            f"{a.get('name') or a.get('code')} 异动"
            f"{a.get('kind')} {a.get('pct')}%")
    if not indices:
        risk_notes.append("指数无数据（采集未就绪）")
    if not summary.get("valid_count"):
        risk_notes.append("全市场宽度无数据（非交易时段或采集未就绪）")
    return {
        "kind": kind, "label": LABELS.get(kind, kind),
        "date": now.date().isoformat(),
        "generated_at": now.isoformat(timespec="seconds"),
        "quote_time": quote_time, "updated_at": updated_at,
        "indices": indices, "summary": summary,
        "watchlist": watchlist,
        "anomalies": anomalies,
        "news": [{"time": n.get("time"), "text": n.get("text"),
                  "source": n.get("source"),
                  "credibility": n.get("credibility"),
                  "label": ("传闻未证实"
                            if n.get("credibility")
                            == "rumor_unverified" else None)}
                 for n in news],
        "risk_notes": risk_notes,
        "basis": "免费公开源快照；传闻未证实、澄清不作利好；"
                 "资金/量价为统计推断非真实账户",
    }


def render_text(payload):
    lines = [f"【观澜{LABELS.get(payload['kind'], payload['kind'])}】"
             f"{payload['date']} {payload['generated_at'][11:16]}"]
    idx = payload.get("indices") or []
    if idx:
        lines.append("指数：" + "；".join(
            f"{i.get('name')} {i.get('price')} ({i.get('pct')}%)"
            for i in idx[:4]))
    else:
        lines.append("指数：无数据")
    s = payload.get("summary") or {}
    if s.get("valid_count"):
        lines.append(
            f"宽度：涨{s.get('up')}/跌{s.get('down')}"
            f"/平{s.get('flat')}，成交额"
            f"{_fmt_amount(s.get('total_amount'))}，"
            f"涨停{s.get('limit_up')}")
    else:
        lines.append("宽度：无数据")
    watch = payload.get("watchlist") or []
    if watch:
        lines.append("自选：" + "；".join(
            f"{w['name'] or w['code']} "
            + (f"{w['pct']}%" if w.get("pct") is not None
               else "无实时行情") for w in watch))
    for n in (payload.get("news") or [])[:5]:
        tag = f"[{n['label']}]" if n.get("label") else ""
        lines.append(f"快讯{tag}：{str(n.get('text') or '')[:80]}")
    for note in payload.get("risk_notes") or []:
        lines.append(f"排雷提示：{note}")
    lines.append(f"口径：{payload.get('basis')}")
    lines.append(f"锁定哈希：{content_hash(payload)[:16]}…"
                 "（落库快照可验证未篡改）")
    return "\n".join(lines)


def generate(state, kind, now=None, push=True):
    """Build, lock (store+hash) and optionally push one briefing.

    Returns the stored record, or None when today's briefing of
    this kind already exists (idempotent scheduler)."""
    now = now or datetime.now(TZ)
    payload = build_payload(state, kind, now=now)
    digest = content_hash(payload)
    row_id = database.save_briefing(
        payload["date"], kind, payload["generated_at"], payload,
        digest)
    if row_id is None:
        return None
    record = database.get_briefing(row_id)
    if push:
        result = webhook.send_text(render_text(payload))
        if result.get("sent"):
            database.mark_briefing_pushed(row_id)
            record = database.get_briefing(row_id)
        record["push_status"] = result.get("status")
    return record


def run_due(state, now=None):
    """Generate every due briefing; failures never propagate."""
    out = []
    for kind in due_kinds(now):
        try:
            record = generate(state, kind, now=now)
            if record:
                out.append(record)
        except Exception:
            logger.warning("briefing %s failed", kind, exc_info=True)
    return out
