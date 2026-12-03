"""M2 knowledge base: load structured entries, search, tag events.

Entries live in <package>/knowledge/guanlan-knowledge-base.json
(override with GUANLAN_KB env var). Event tagging is keyword based:
anomaly kinds and news text are matched against entry tags plus a small
synonym map, returning the most relevant knowledge entries.
"""
import json
import os

_cache = None

# Extra keyword -> tag synonyms for event text matching.
SYNONYMS = {
    "涨停": ["涨停", "连板"], "连板": ["连板", "梯队"], "封板": ["封板"],
    "炸板": ["炸板", "追高"], "业绩预增": ["业绩", "成长股"],
    "净利润增长": ["业绩"], "重大合同": ["订单"], "中标": ["订单"],
    "订单": ["订单"], "回购": ["公告"], "增持": ["公告"],
    "重组": ["公告", "困境"], "收购": ["公告"], "获批": ["催化"],
    "传闻": ["传闻", "逆向"], "网传": ["传闻"], "澄清": ["澄清", "证伪"],
    "互动易": ["互动易", "公开信息"], "产能": ["产能", "公开信息"],
    "客户": ["公开信息"], "龙头": ["龙头", "领涨"], "板块": ["板块", "轮动"],
    "放量": ["放量", "量价"], "突破": ["突破", "枢轴"], "新高": ["新高"],
    "北向": ["北向"], "龙虎榜": ["龙虎榜"], "机构": ["机构"],
    "情绪": ["情绪周期"], "追高": ["追高", "T+1"],
}

KIND_TAGS = {
    "new_limit_up": ["涨停", "连板", "梯队", "追高"],
    "surge": ["急涨", "量价", "关键点"],
    "volume_surge_up": ["放量", "量价", "突破"],
    "uptrend": ["趋势", "领涨", "相对强度"],
    "sector_surge": ["板块", "轮动", "龙头", "共振"],
    "sector_day_extreme": ["板块", "主线", "情绪周期"],
}


def kb_path():
    env = os.environ.get("GUANLAN_KB")
    if env:
        return env
    root = os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.dirname(os.path.abspath(__file__)))))
    return os.path.join(root, "knowledge", "guanlan-knowledge-base.json")


def load_kb():
    global _cache
    if _cache is None:
        with open(kb_path(), encoding="utf-8") as f:
            _cache = json.load(f)
    return _cache


def entries(category="", q=""):
    items = load_kb()["entries"]
    if category:
        items = [e for e in items if e["category"] == category]
    if q:
        ql = q.lower()
        items = [e for e in items if ql in json.dumps(
            e, ensure_ascii=False).lower()]
    return items


def get_entry(entry_id):
    for e in load_kb()["entries"]:
        if e["id"] == entry_id:
            return e
    return None


def tag_event(text="", kind="", limit=3):
    """Return (tags, related entry summaries) for a news/anomaly event."""
    tags = set(KIND_TAGS.get(kind, []))
    for kw, mapped in SYNONYMS.items():
        if kw in (text or ""):
            tags.update(mapped)
    scored = []
    for e in load_kb()["entries"]:
        hit = len(tags & set(e.get("tags", [])))
        if hit:
            scored.append((hit, e))
    scored.sort(key=lambda x: -x[0])
    related = [{"id": e["id"], "title": e["title"],
                "category": e["category"], "core": e["core"]}
               for _, e in scored[:limit]]
    return sorted(tags), related
