"""每只异动股原因卡: evidence aggregation with credibility labels.

Rules (unchanged): 传闻标注未证实且不作利好；澄清否认不作利好；
政策只作上下文；无明确催化明说。Evidence window is anomaly time
-48h..+2h; items published after the anomaly are labelled 异动后，
never presented as known beforehand. Sector attribution only from a
real board mapping / constituent membership — never guessed by name.
"""
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from . import evidence
from .symbols import linked_stock_codes

TZ = ZoneInfo("Asia/Shanghai")
KIND_LABELS = {
    "new_limit_up": "新封涨停", "surge": "急涨", "volume_surge_up": "放量拉升",
    "uptrend": "强势上行", "broken_board": "炸板回落",
    "new_limit_down": "新封跌停", "plunge": "急跌",
    "volume_plunge_down": "放量下挫",
}
BASIS = ("证据窗=异动时刻前48小时至后2小时（按有效时间"
         "max(发布时间,首次抓取)）；异动后发布单独标注；"
         "传闻未证实不作利好，澄清否认不作利好，政策只作上下文；"
         "板块归属来自东财板块映射/成分股成员关系，取不到明示无数据")


def _direct(item, code, name, codes=None, text=None):
    if codes is None:
        codes = linked_stock_codes(item)
    if codes:
        return code in codes
    return bool(name and len(name) >= 3
                and name in (text if text is not None
                             else str(item.get("text") or "")))


def build_cards(anomalies, news_items, sectors=None, board_map=None,
                sector_members=None, window_hours=48):
    sectors = sectors or {}
    board_map = board_map or {}
    sector_members = sector_members or {}
    items = evidence.link_clarifications(
        evidence.dedupe_news(list(news_items or [])))
    # Precompute per-item facts once: the card loop is
    # codes x items, and effective_time parsing + linked-code
    # extraction per pair dominated (500x500 measured ~4.5s).
    prepared = []
    for item in items:
        when = evidence.effective_time(item)
        if when is None:
            continue
        prepared.append((
            item, when, linked_stock_codes(item),
            str(item.get("text") or ""),
            item.get("credibility") in ("policy", "local_policy")))
    by_code = {}
    for event in anomalies or []:
        if str(event.get("kind") or "").startswith("sector"):
            continue
        code = str(event.get("code") or "")
        if code:
            by_code.setdefault(code, []).append(event)
    cards = []
    for code, events in by_code.items():
        events.sort(key=lambda e: e.get("ts") or 0, reverse=True)
        latest = events[0]
        name = latest.get("name") or ""
        anchor = datetime.fromtimestamp(
            int(latest.get("ts") or time.time()), TZ)
        board = (board_map.get(code) or {}).get("board_name")
        direct, policy = [], []
        window_start = anchor - timedelta(hours=window_hours)
        window_end = anchor + timedelta(hours=2)
        for item, when, codes, text, is_policy in prepared:
            if not (window_start <= when <= window_end):
                continue
            hit = _direct(item, code, name, codes=codes, text=text)
            board_hit = bool(board and board in text)
            if is_policy and (hit or board_hit):
                policy.append((item, when))
            elif hit and not is_policy:
                direct.append((item, when))
        def fmt(pair):
            item, when = pair
            return {
                "title": str(item.get("text") or "")[:140],
                "source": item.get("source") or "",
                "credibility": item.get("credibility") or "",
                "label": evidence.classify(item),
                "time": item.get("time") or "",
                "first_seen_at": item.get("first_seen_at") or "",
                "url": item.get("url") or "",
                "copies": item.get("copies", 1),
                "keywords": item.get("keywords") or [],
                "denies": item.get("denies") or "",
                "relation": "异动后发布" if when > anchor else "异动前已知",
            }
        direct_ev = [fmt(p) for p in sorted(
            direct, key=lambda p: p[1], reverse=True)][:8]
        policy_ev = [fmt(p) for p in sorted(
            policy, key=lambda p: p[1], reverse=True)][:4]
        labels = {e["label"] for e in direct_ev}
        has_clarify = "澄清否认" in labels
        has_rumor = "传闻未证实" in labels
        # 未标注来源只展示，不升级为明确催化；只有明确类别才算。
        catalyst_labels = {"官方公告", "公司口径", "利好催化"}
        has_catalyst = bool(labels & catalyst_labels)
        if has_clarify:
            conclusion, detail = (
                "存在澄清否认",
                "已有澄清否认，相关传闻不作利好；异动原因不能归于被否认事项")
        elif has_catalyst:
            # Evidence published only after the anomaly must not be
            # worded as known beforehand (no lookahead in wording).
            known_before = any(
                e["relation"] == "异动前已知" for e in direct_ev
                if e["label"] in catalyst_labels)
            conclusion, detail = (
                "有明确催化",
                "异动前窗内有公告/公司口径/媒体催化证据（见出处与可信度）"
                if known_before else
                "催化证据为异动后发布，不能倒推为异动前已知原因"
                "（见出处与可信度）")
        elif has_rumor:
            conclusion, detail = (
                "仅传闻未证实",
                "只有未证实传闻，未经公司/官方确认，不作利好依据")
        elif policy_ev:
            conclusion, detail = (
                "仅政策上下文",
                "只有政策方向上下文，政策不单独等同个股催化")
        else:
            conclusion, detail = (
                "无明确催化",
                "证据窗内无直接关联公告/新闻，不编造原因；"
                "可能为资金/情绪驱动（资金流为分档统计口径）")
        # Sector evidence from real membership / board mapping only.
        sector_ev = []
        member_codes = sector_members.get(code) or []
        for scode in member_codes:
            s = sectors.get(scode) or {}
            if s:
                sector_ev.append({
                    "code": scode, "name": s.get("name"),
                    "kind": s.get("kind"), "pct": s.get("pct"),
                    "leader": s.get("leader"),
                    "leader_pct": s.get("leader_pct"),
                    "attribution": "成分股成员关系"})
        if board and not sector_ev:
            match = next((s for s in sectors.values()
                          if s.get("name") == board), None)
            sector_ev.append({
                "code": None, "name": board, "kind": "industry",
                "pct": (match or {}).get("pct"),
                "leader": (match or {}).get("leader"),
                "leader_pct": (match or {}).get("leader_pct"),
                "attribution": "东财行业板块映射"
                + ("" if match else "（板块行情无数据）")})
        cards.append({
            "code": code, "name": name,
            "symbol": latest.get("symbol") or "",
            "anomaly_count": len(events),
            "latest": {
                "kind": latest.get("kind"),
                "kind_label": KIND_LABELS.get(latest.get("kind"),
                                              latest.get("kind")),
                "time": anchor.strftime("%Y-%m-%d %H:%M:%S"),
                "price": latest.get("price"), "pct": latest.get("pct"),
                "move_pct": latest.get("move_pct"),
                "amount_inc": latest.get("amount_inc"),
                "amount": latest.get("amount")},
            "kinds": sorted({KIND_LABELS.get(e.get("kind"), e.get("kind"))
                             for e in events}),
            "conclusion": conclusion, "conclusion_detail": detail,
            "evidence": direct_ev, "policy_context": policy_ev,
            "sector_evidence": sector_ev,
            "sector_note": (None if sector_ev else
                            "板块归属无数据（映射/成分股取不到），"
                            "不以强势板块冒充归因"),
        })
    cards.sort(key=lambda c: c["latest"]["time"], reverse=True)
    return {"basis": BASIS, "count": len(cards), "cards": cards,
            "evidence_pool": len(items)}
