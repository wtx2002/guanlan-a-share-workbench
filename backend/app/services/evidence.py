"""Shared evidence layer for picks / analysis card / report (PR3).

One rule set everywhere: rumors are shown labelled 传闻未证实 and
add NO opportunity points; clarification denials subtract and link
back to the claim they deny; items published after the as-of moment
never enter that moment's scoring (no lookahead); syndicated copies
of the same story count once. Missing / undisclosed / no-match /
stale / source-down are distinct states, never merged into 无数据.
"""
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Shanghai")
CLARIFY_DENY = ("不存在", "不属实", "未涉及", "没有", "否认", "无相关",
                "未开展", "尚未", "不涉及", "不实")


def parse_time(value):
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=TZ)
    try:
        return datetime.strptime(str(value or "")[:19],
                                 "%Y-%m-%d %H:%M:%S").replace(tzinfo=TZ)
    except ValueError:
        return None


def is_clarification_denial(text):
    text = str(text or "")
    return "澄清" in text and any(w in text for w in CLARIFY_DENY)


def classify(item):
    """official/company/media/social/rumor/clarification label."""
    text = str(item.get("text") or "")
    if is_clarification_denial(text):
        return "澄清否认"
    if item.get("credibility") == "rumor_unverified":
        return "传闻未证实"
    # Unknown/missing credibility must not default to 利好催化:
    # an unlabelled source is not a verified catalyst.
    return {"official": "官方公告", "policy": "政策方向",
            "local_policy": "地方政策",
            "company": "公司口径",
            "media": "利好催化", "social": "舆情"}.get(
                item.get("credibility"), "未标注来源")


def _norm_text(text):
    return re.sub(r"[\W_]+", "", str(text or ""), flags=re.UNICODE)


def story_key(item):
    """Syndication-resistant key that cannot swallow another
    company's templated announcement: linked stock codes are part
    of the key, media datelines (【财联社…电】) are stripped, and
    the company-name head is kept (diagnosis Phase 1)."""
    text = re.sub(r"【[^】]{0,30}电】", "", str(item.get("text") or ""))
    text = re.sub(r"^[^，。]{0,12}电[讯]?[：:]", "", text)
    norm = _norm_text(text)
    from .symbols import linked_stock_codes
    codes = ",".join(sorted(linked_stock_codes(item)))
    if len(norm) <= 24:
        return f"{codes}|{norm}"
    core = norm[12:-12] if len(norm) > 48 else norm
    return f"{codes}|{norm[:12]}|{core[:60]}"


_CREDIBILITY_RANK = {"official": 0, "policy": 1, "local_policy": 2,
                     "company": 3, "media": 4, "social": 5,
                     "rumor_unverified": 6}


def _copy_rank(item):
    """Deterministic representative choice among syndicated copies,
    independent of input order: earliest effective availability
    (max(published, first_seen)), then highest catalyst score, then
    most credible source, then source/text as stable tie-breaks."""
    when = effective_time(item)
    try:
        score = float(item.get("score") or 0)
    except (TypeError, ValueError):
        score = 0.0
    return (when is None, when, -score,
            _CREDIBILITY_RANK.get(item.get("credibility"), 5),
            str(item.get("source") or ""), str(item.get("text") or ""))


def dedupe_news(items):
    """Collapse syndicated copies; keep the earliest-available
    version and record how many copies were merged (转载只算一条).

    The representative copy is chosen by _copy_rank, never by input
    position, so swapping copy order cannot change scoring. Callers
    doing as-of replay should still filter by research moment first
    (see ai_analysis.news_scores), so only then-visible versions
    compete."""
    groups, order = {}, []
    for item in items or []:
        key = story_key(item)
        if not key:
            key = ("__nokey__", len(order))
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(item)
    out = []
    for key in order:
        copies = groups[key]
        entry = dict(min(copies, key=_copy_rank))
        entry["copies"] = len(copies)
        out.append(entry)
    return out


def effective_time(item):
    """When the system could first act on an item:
    max(published_at, first_seen_at). A story stamped 14:30 but first
    seen by us at 15:30 was NOT available to a 15:00 replay."""
    published = parse_time(item.get("time"))
    first_seen = parse_time(item.get("first_seen_at"))
    candidates = [t for t in (published, first_seen) if t]
    return max(candidates) if candidates else None


def as_of_filter(items, as_of, window_hours=24):
    """Only items effectively available in [as_of-window, as_of]
    (inclusive both ends, matching news_scores' 24h window).

    Availability is max(published_at, first_seen_at): late-arriving
    items never leak into an earlier replay (no lookahead)."""
    as_of = parse_time(as_of) or datetime.now(TZ)
    cutoff = as_of - timedelta(hours=window_hours)
    out = []
    for item in items or []:
        when = effective_time(item)
        if when is None or when < cutoff or when > as_of:
            continue
        out.append(item)
    return out


def link_clarifications(items):
    """Annotate clarification items with the rumor claim they deny
    (same stock code, earlier rumor), when identifiable."""
    rumors = [i for i in items if classify(i) == "传闻未证实"]
    for item in items:
        if classify(item) != "澄清否认":
            continue
        from .symbols import linked_stock_codes
        codes = linked_stock_codes(item)
        match = next((r for r in rumors
                       if codes & linked_stock_codes(r)
                       or (r.get("text") and item.get("text")
                           and _norm_text(r["text"])[:12]
                           in _norm_text(item["text"]))), None)
        item["denies"] = (match.get("text", "")[:90] if match
                          else "未匹配到原传闻条目")
    return items


def evidence_item(item, points, snapshot_id=None):
    return {
        "title": str(item.get("text") or "")[:90],
        "source": item.get("source", ""),
        "credibility": item.get("credibility", ""),
        "label": classify(item),
        "catalyst_score": item.get("score", 0),
        "points": round(points, 1),
        "time": item.get("time", ""),
        "first_seen_at": item.get("first_seen_at") or item.get("time", ""),
        "url": item.get("url", ""),
        "copies": item.get("copies", 1),
        "denies": item.get("denies", ""),
        "snapshot_id": snapshot_id,
    }


def availability(state, detail=""):
    """Distinct evidence-availability states (PR3)."""
    labels = {
        "ok": "已核查", "no_match": "无匹配记录",
        "undisclosed": "未披露", "stale": "数据过期",
        "source_down": "数据源不可用", "cold_cache": "缓存未就绪",
        "missing": "无数据",
    }
    return {"status": labels.get(state, state), "state": state,
            "detail": detail}
