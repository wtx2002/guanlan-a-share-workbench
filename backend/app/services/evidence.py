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
    if isinstance(value, (int, float)) and value > 1e8:
        # Epoch seconds (ingested_at stored as ts in some rows).
        try:
            return datetime.fromtimestamp(value, TZ)
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value or "").strip()
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        moment = None
    if moment is not None:
        return moment if moment.tzinfo else moment.replace(tzinfo=TZ)
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text[:19], fmt).replace(tzinfo=TZ)
        except ValueError:
            continue
    return None


# Field names under which the moment this system could first act on
# an item may be recorded. Published time alone never proves the
# item was visible then (2026-12-10 review: 10:00 stamp collected
# 10:04 leaked into a 10:01 replay).
INGESTED_FIELDS = ("first_seen_at", "available_at", "ingested_at",
                   "collected_at", "ingested_time", "available_time")


def ingested_time(item):
    """Latest recorded ingested/available time, or None.

    Several aliases may be present; replay takes the latest
    parseable one so no alias can backdate visibility past another
    recorded availability moment. Unparseable values are ignored,
    never guessed."""
    candidates = [parse_time((item or {}).get(f))
                  for f in INGESTED_FIELDS]
    candidates = [t for t in candidates if t]
    return max(candidates) if candidates else None


def availability_status(item):
    """known / unknown_missing_ingested_time for one item."""
    return ("known" if ingested_time(item) is not None
            else "unknown_missing_ingested_time")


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
    max(published_at, ingested/available_at). A story stamped 14:30
    but first seen by us at 15:30 was NOT available to a 15:00
    replay. With no ingested time recorded this falls back to the
    published stamp for live display/scoring; as_of_filter (the
    replay gate) is stricter and refuses to assume visibility."""
    published = parse_time(item.get("time"))
    ingested = ingested_time(item)
    candidates = [t for t in (published, ingested) if t]
    return max(candidates) if candidates else None


def as_of_filter(items, as_of, window_hours=24):
    """Replay gate: only items provably available in
    [as_of-window, as_of] (inclusive both ends, matching
    news_scores' 24h window).

    Both the published stamp and a recorded ingested/available
    time must be at/before as_of. An item with no ingested time is
    excluded conservatively (its visibility at as_of cannot be
    proven from the published stamp alone) and labelled
    availability_status=unknown_missing_ingested_time on the item
    so callers can surface the gap instead of silently assuming
    it was visible."""
    as_of = parse_time(as_of) or datetime.now(TZ)
    cutoff = as_of - timedelta(hours=window_hours)
    out = []
    for item in items or []:
        ingested = ingested_time(item)
        if ingested is None:
            item["availability_status"] = \
                "unknown_missing_ingested_time"
            continue
        item["availability_status"] = "known"
        when = effective_time(item)
        if when is None or when < cutoff or when > as_of:
            continue
        out.append(item)
    return out


# Salient matter keywords for clarification<->rumor matching. Same
# stock code alone is NOT the same matter: a 10:00 denial of a
# restructuring rumor must not be paired with a 10:30 (or earlier,
# different-matter) mine-acquisition rumor for the same code
# (2026-12-10 review). A pair needs a shared matter keyword, or a
# strong verbatim overlap when neither side carries a keyword.
_MATTER_KEYWORDS = (
    "收购", "重组", "借壳", "注入", "剥离", "出售", "转让", "合资",
    "矿山", "订单", "合同", "中标", "回购", "增持", "减持", "定增",
    "发债", "分红", "送股", "业绩", "利润", "亏损", "预增", "预减",
    "停产", "扩产", "建厂", "投资", "合作", "授权", "专利", "获批",
    "临床", "量产", "供货", "涨价", "降价", "上市", "退市", "立案",
    "处罚", "诉讼", "仲裁", "担保", "质押", "解禁", "破产", "重整",
    "停牌", "复牌", "控制权", "实控人", "股东", "客户", "供应商",
    "产能", "产线", "项目", "园区", "基地", "补贴", "政策", "招标",
    "采购", "销售", "出口", "进口", "关税", "制裁", "事故", "安全",
    "环保", "造假", "财务", "审计", "高管", "离职", "辞职", "被查",
)
_GENERIC_WORDS = ("传闻", "澄清", "不存在", "不属实", "未涉及",
                  "没有", "否认", "无相关", "未开展", "尚未",
                  "不涉及", "不实", "公司", "事项", "相关", "市场",
                  "消息", "公告", "说明", "称", "将", "拟", "筹划")


def _matter_keywords(text):
    text = str(text or "")
    return {w for w in _MATTER_KEYWORDS if w in text}


def _matter_overlap(rumor_text, clarify_text):
    """(shared_keywords, strong_verbatim) for a candidate pair."""
    shared = _matter_keywords(rumor_text) & \
        _matter_keywords(clarify_text)
    def stripped(text):
        norm = _norm_text(text)
        for word in _GENERIC_WORDS:
            norm = norm.replace(word, "")
        return norm
    rumor_norm, clarify_norm = stripped(rumor_text), \
        stripped(clarify_text)
    strong = False
    if len(rumor_norm) >= 6 and len(clarify_norm) >= 6:
        # A shared verbatim run of >=6 chars (after generic words
        # are stripped) is the same claim quoted back.
        strong = any(rumor_norm[i:i + 6] in clarify_norm
                     for i in range(len(rumor_norm) - 5))
    return shared, strong


def link_clarifications(items):
    """Annotate clarification items with the rumor claim they deny.

    A match must be (a) a rumor effectively available strictly
    before the clarification, (b) the same stock (when both sides
    carry codes), and (c) the same matter (shared matter keyword
    or strong verbatim overlap). Anything else is labelled
    denies_status=unmatched/uncertain with the reason, never
    silently paired with the first same-code rumor."""
    from .symbols import linked_stock_codes
    rumors = [i for i in items if classify(i) == "传闻未证实"]
    for item in items:
        if classify(item) != "澄清否认":
            continue
        codes = linked_stock_codes(item)
        clarify_when = effective_time(item)
        candidates, saw_earlier_same_code = [], False
        for rumor in rumors:
            rumor_when = effective_time(rumor)
            rumor_codes = linked_stock_codes(rumor)
            if codes and rumor_codes and not codes & rumor_codes:
                continue
            if clarify_when is None or rumor_when is None or \
                    rumor_when >= clarify_when:
                continue
            if codes & rumor_codes:
                saw_earlier_same_code = True
            shared, strong = _matter_overlap(
                rumor.get("text"), item.get("text"))
            if not shared and not strong:
                continue
            if not codes & rumor_codes and not strong:
                # No shared code: keyword coincidence alone does
                # not identify the same company's claim.
                continue
            candidates.append(
                (len(shared), 1 if strong else 0, rumor_when, rumor))
        if not candidates:
            item["denies_status"] = "unmatched"
            if clarify_when is None:
                item["denies"] = "未匹配到原传闻条目（澄清时间缺失，" \
                                 "无法确认先后）"
                item["denies_status"] = "uncertain"
            elif saw_earlier_same_code:
                item["denies"] = "未匹配到原传闻条目（同股更早传闻" \
                                 "事项不一致，不确定）"
            else:
                item["denies"] = "未匹配到原传闻条目（无更早的" \
                                 "同事项传闻）"
            continue
        candidates.sort(key=lambda c: (c[0], c[1], c[2]))
        best = candidates[-1]
        tied = [c for c in candidates
                if c[0] == best[0] and c[1] == best[1]
                and c[3] is not best[3]
                and _norm_text(c[3].get("text"))
                != _norm_text(best[3].get("text"))]
        if tied and best[2] == max(c[2] for c in tied):
            item["denies"] = "不确定：多条更早同事项传闻无法区分" \
                             "原传闻条目"
            item["denies_status"] = "uncertain"
            continue
        item["denies"] = best[3].get("text", "")[:90]
        item["denies_status"] = "matched"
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
        # Never backfill first_seen_at from the published stamp:
        # missing ingested time is labelled, not disguised.
        "first_seen_at": item.get("first_seen_at") or "",
        "ingested_at": (ingested_time(item).isoformat(
            timespec="seconds") if ingested_time(item) else ""),
        "availability_status": availability_status(item),
        "url": item.get("url", ""),
        "copies": item.get("copies", 1),
        "denies": item.get("denies", ""),
        "denies_status": item.get("denies_status", ""),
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
