"""AI 自动分析: knowledge-grounded rule scoring for short/long potential.

Transparent rule model distilled from the knowledge base (Livermore key
points, limit-up ladder, volume-price, Buffett circle of competence /
margin of safety, Fisher growth stocks, second-level thinking, FOMO and
disposition-effect risk warnings). Every pick carries its total score
split into four parts (breakdown), the reasons that produced it,
related knowledge entries and risk notes:

  market      行情分: existing short/long knowledge rules (see below)
  news        新闻催化分: last-24h items linked to the stock from the
              7 public news sources, weighted by credibility; rumors
              (传闻未证实) add only a capped amount, clarification
              denials (澄清否认) subtract
  institution 机构动向分: 龙虎榜 institution-seat net buy/sell, 股通
              seat net, block-trade discount penalty (post-close data)
  volume      量价信号分: snapshot inference 进场/低吸 add, 撤离
              subtracts (not real account data)

Weights are hard-coded in WEIGHTS and echoed in the API payload so the
page can show them. Any source failing only zeroes its own part and
marks it missing; the rest of the board still ranks.

Data: Sina hs_a paginated full market + sector tables, 7-source news,
Eastmoney datacenter billboard/block trades. Cached 60s.

Research aid only: not investment advice, never auto-trades.
"""
import math
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from ..sources import news as news_src
from ..sources import sina
from . import capital as cap
from . import evidence as ev
from . import snapshot as snap
logger = logging.getLogger(__name__)
from . import knowledge as kb

DISCLAIMER = ("AI自动分析为知识库规则驱动的透明评分模型，融合行情、"
              "新闻催化、机构动向与量价信号，仅供研究参考，非投资建议；"
              "不自动下单。传闻未证实只展示不加分，龙虎榜/大宗为盘后披露，"
              "量价信号为推断非真实账户数据。短线榜追高风险大，长线榜"
              "仅用单日估值与规模粗筛，未核查财报趋势与公司质地。")

# Transparent fusion weights (shown on the page via the API payload).
WEIGHTS = {
    "news": {
        "window_hours": 24, "min_catalyst_score": 4,
        "points_per_score": 0.5, "per_item_cap": 6.0, "total_cap": 12.0,
        "credibility_multiplier": {"official": 1.0, "company": 0.9,
                                   "media": 0.7, "social": 0.3,
                                   "rumor_unverified": 0.25},
        "rumor_total_cap": 0.0,  # PR3: 传闻只展示不加机会分
        "clarification_penalty": -6.0,
        "clarification_floor": -8.0,
        "label": ("近24h关联新闻：催化分×0.5×可信度（公告1.0/互动易0.9/"
                  "媒体0.7/舆情0.3），单条封顶6、总封顶12，"
                  "同股多条边际递减×0.6^n，传闻未证实只展示不加分，"
                  "澄清否认每条-6（下限-8），转载只算一条，"
                  "未来时间新闻不进当时评分"),
    },
    "institution": {
        "net_yi_multiplier": 3.0, "net_cap": 10.0,
        "connect_multiplier": 2.0, "connect_cap": 4.0,
        "block_discount_tiers": [[10, -4.0], [5, -3.0], [2, -1.5],
                                 [0, -0.5]],
        "total_cap": 12.0, "total_floor": -12.0,
        "label": ("机构席位净额(亿)×3封顶±10 + 股通席位净额(亿)×2封顶±4 "
                  "- 大宗折价罚分（≥10%:-4/≥5%:-3/≥2%:-1.5/>0:-0.5），"
                  "合计封顶±12"),
    },
    "volume": {
        "main_entry": 5.0, "dip_buy": 3.0, "main_exit": -7.0,
        "label": "量价推断：主力进场+5 / 低吸+3 / 主力撤离-7",
    },
    "market": {
        "label": ("行情分沿用知识库规则：短线=动量+成交额+健康换手+贴近"
                  "日高（扣分歧/20cm追高）；长线=市值+流动性+PE/PB估值"
                  "+温和上涨（剔ST/负PE/高估值/小市值）"),
    },
}

SHORT_KNOWLEDGE = ["person-01", "ashare-01", "ashare-05",
                   "behavior-13", "behavior-02"]
LONG_KNOWLEDGE = ["person-04", "book-12", "finance-07"]

_cache = {"ts": 0.0, "data": None}
_lock = threading.Lock()
CACHE_TTL = 60


def _f(s, key):
    try:
        return float(s.get(key) or 0)
    except (TypeError, ValueError):
        return 0.0


def _is_st(name):
    return "ST" in (name or "").upper()


def short_score(s):
    """Short-term potential: momentum + amount + healthy turnover +
    close near intraday high; penalise divergence and 20cm chasing."""
    if _is_st(s.get("name")):
        return None
    pct, amt, turn = _f(s, "pct"), _f(s, "amount"), _f(s, "turnover")
    price, high = _f(s, "price"), _f(s, "high")
    score, reasons, risks = 0.0, [], []
    # Board-aware limit: a ChiNext/STAR stock at +10% is not limit-up.
    from .anomaly import limit_pct
    lim = limit_pct(str(s.get("code") or ""), s.get("name"))
    if pct >= lim:
        score += 10
        reasons.append("涨停梯队（情绪龙头结构）")
        risks.append("涨停次日高开兑现风险，T+1无法当日止损")
    elif 3 <= pct:
        score += min(pct, 9.5) * 2
        reasons.append(f"动量+{pct:.1f}%（利弗莫尔关键点突破）")
    elif 1 <= pct < 3:
        score += pct * 1.5
        reasons.append(f"温和走强+{pct:.1f}%")
    if amt >= 2e9:
        score += 12
        reasons.append(f"成交{amt / 1e8:.0f}亿（量价共振）")
    elif amt >= 1e9:
        score += 9
        reasons.append(f"成交{amt / 1e8:.0f}亿")
    elif amt >= 5e8:
        score += 6
        reasons.append(f"成交{amt / 1e8:.1f}亿")
    elif amt >= 2e8:
        score += 3
    if 3 <= turn <= 15:
        score += 6
        reasons.append(f"换手{turn:.1f}%健康")
    elif turn > 25:
        score -= 6
        reasons.append(f"换手{turn:.1f}%过高")
        risks.append("换手过高分歧大，谨防FOMO追高接盘")
    if high > 0 and price >= high * 0.99:
        score += 6
        reasons.append("收盘贴近日高（强势收尾）")
    if pct >= 19.5:
        score -= 4
        risks.append("20cm涨停追高风险，次日波动极大")
    risks.append("短线波动大，先定失效位再考虑，勿处置效应扛亏")
    return round(score, 1), reasons, risks


def long_score(s):
    """Long-term potential: size + liquidity + valuation sanity +
    steady day; exclude ST, negative or extreme PE/PB, small caps.
    mktcap unit from Sina node API is 万元."""
    per, pb, mktcap = _f(s, "per"), _f(s, "pb"), _f(s, "mktcap")
    if _is_st(s.get("name")) or per <= 0 or per > 60 or pb <= 0 or pb > 8:
        return None
    if mktcap < 3e6:  # < 300亿
        return None
    pct, amt, turn = _f(s, "pct"), _f(s, "amount"), _f(s, "turnover")
    score, reasons, risks = 0.0, [], []
    score += min(20, math.log10(mktcap / 1e4) * 8)
    reasons.append(f"市值{mktcap / 1e4:.0f}亿（规模与抗风险）")
    if amt >= 1e9:
        score += 12
        reasons.append(f"成交{amt / 1e8:.0f}亿流动性好")
    elif amt >= 5e8:
        score += 8
        reasons.append(f"成交{amt / 1e8:.1f}亿")
    if per < 15:
        score += 14
        reasons.append(f"PE{per:.1f}低估（安全边际）")
    elif per < 25:
        score += 10
        reasons.append(f"PE{per:.1f}合理")
    elif per < 40:
        score += 5
        reasons.append(f"PE{per:.1f}偏高需成长兑现")
    if pb < 2:
        score += 8
        reasons.append(f"PB{pb:.2f}低")
    elif pb < 4:
        score += 4
        reasons.append(f"PB{pb:.2f}")
    if 0 < pct < 5:
        score += 5
        reasons.append("温和上涨非亢奋")
    if 0.5 <= turn <= 5:
        score += 4
        reasons.append(f"换手{turn:.1f}%适中")
    risks.append("低PE可能是周期顶部或价值陷阱，需第二层次思维核查")
    risks.append("长线须在能力圈内核查财报与护城河（费舍十五点）")
    return round(score, 1), reasons, risks


_CLARIFY_DENY = ("不存在", "不属实", "未涉及", "没有", "否认", "无相关",
                 "未开展", "尚未", "不涉及")


def _is_clarification_denial(text):
    return "澄清" in text and any(w in text for w in _CLARIFY_DENY)


def _news_linked_codes(item, name_to_code):
    codes = set()
    for s in item.get("stocks") or []:
        sym = str(s.get("symbol") or "")
        m = re.search(r"(\d{6})$", sym)
        if m:
            codes.add(m.group(1))
    if codes:
        # Item already carries its associated stocks; name matching on
        # top would misattribute e.g. a sponsor broker named in another
        # company's announcement.
        return codes
    text = item.get("text") or ""
    for name, code in name_to_code.items():
        if len(name) >= 3 and name in text:
            codes.add(code)
    return codes


def news_scores(news_items, stocks, now=None):
    """Per-code news catalyst score + evidence from last-24h items.

    Positive items need catalyst score >= min_catalyst_score; points =
    score * 0.5 * credibility multiplier, capped per item and in total;
    rumor_unverified contributions are additionally capped in aggregate
    and labelled 传闻未证实. Clarification denials subtract instead.
    """
    w = WEIGHTS["news"]
    now = now or datetime.now(ZoneInfo("Asia/Shanghai"))
    cutoff = now - timedelta(hours=w["window_hours"])
    name_to_code = {str(s.get("name") or ""): str(s.get("code") or "")
                    for s in stocks if s.get("name") and s.get("code")}
    per_code = {}
    # Shared evidence rules: dedupe syndication, link clarifications,
    # strict as-of (future items never score at this moment).
    items = ev.link_clarifications(ev.dedupe_news(news_items))
    for item in items:
        # Availability = max(published, first_seen): an item stamped
        # 14:30 but first seen 15:30 cannot score at 15:00.
        when = ev.effective_time(item)
        if when is None:
            continue
        if when < cutoff or when > now:
            continue
        codes = _news_linked_codes(item, name_to_code)
        if not codes:
            continue
        text = str(item.get("text") or "")
        credibility = item.get("credibility") or "media"
        catalyst = _f(item, "score")
        if _is_clarification_denial(text):
            points, label = w["clarification_penalty"], "澄清否认"
        elif credibility == "rumor_unverified" and \
                catalyst >= w["min_catalyst_score"]:
            points, label = 0.0, "传闻未证实"  # 展示标注，不加机会分
        elif catalyst >= w["min_catalyst_score"]:
            mult = w["credibility_multiplier"].get(credibility, 0.5)
            points = min(w["per_item_cap"],
                         catalyst * w["points_per_score"] * mult)
            label = "传闻未证实" if credibility == "rumor_unverified" \
                else "利好催化"
        else:
            continue
        for code in codes:
            slot = per_code.setdefault(
                code, {"positive": [], "rumor": [], "penalty": 0.0,
                       "evidence": []})
            if points < 0:
                slot["penalty"] += points
            elif credibility == "rumor_unverified":
                slot["rumor"].append(points)
            else:
                slot["positive"].append(points)
            slot["evidence"].append(ev.evidence_item(item, points))
    out = {}
    for code, slot in per_code.items():
        # Diminishing returns per extra item (×0.6^n) so one event's
        # many announcement documents cannot stack to the cap alone.
        def decayed(values):
            return sum(v * 0.6 ** i for i, v in
                       enumerate(sorted(values, reverse=True)))
        score = min(w["total_cap"], decayed(slot["positive"]))
        score += max(w["clarification_floor"], slot["penalty"])
        ranked = sorted(slot["evidence"], key=lambda e: -abs(e["points"]))
        evidence = ranked[:3]
        # Keep rumor/clarification labels visible even if outranked.
        for label in ("传闻未证实", "澄清否认"):
            extra = next((e for e in ranked if e["label"] == label), None)
            if extra and extra not in evidence:
                evidence = evidence[:2] + [extra] if len(evidence) >= 3 \
                    else evidence + [extra]
        out[code] = {"score": round(score, 1), "evidence": evidence}
    return out


def institution_score(code, capital_maps):
    """机构动向分 for one code from capital maps; (score, evidence)."""
    w = WEIGHTS["institution"]
    maps = capital_maps or {}
    score, evidence = 0.0, []
    inst = (maps.get("institution") or {}).get(code)
    if inst:
        pts = max(-w["net_cap"],
                  min(w["net_cap"], inst["net_yi"] * w["net_yi_multiplier"]))
        score += pts
        evidence.append({"kind": "institution", "net_yi": inst["net_yi"],
                         "seats": inst.get("seats", 0),
                         "points": round(pts, 1),
                         "trade_date": maps.get("trade_date", "")})
    conn = (maps.get("connect") or {}).get(code)
    if conn:
        pts = max(-w["connect_cap"],
                  min(w["connect_cap"],
                      conn["net_yi"] * w["connect_multiplier"]))
        score += pts
        evidence.append({"kind": "connect", "net_yi": conn["net_yi"],
                         "seats": conn.get("seats", 0),
                         "points": round(pts, 1),
                         "trade_date": maps.get("trade_date", "")})
    block = (maps.get("block") or {}).get(code)
    if block and block.get("discount_pct", 0) > 0:
        pts = 0.0
        for threshold, penalty in w["block_discount_tiers"]:
            if block["discount_pct"] >= threshold:
                pts = penalty
                break
        score += pts
        evidence.append({"kind": "block_trade",
                         "discount_pct": block["discount_pct"],
                         "amount_yi": block.get("amount_yi", 0),
                         "points": pts,
                         "trade_date": maps.get("trade_date", "")})
    score = max(w["total_floor"], min(w["total_cap"], score))
    return round(score, 1), evidence


def volume_score_map(stocks):
    """量价信号分 per code from the snapshot (inference, not accounts)."""
    signals = cap.volume_signals(stocks, top=100000)
    out = {}
    for kind, points in (("main_entry", WEIGHTS["volume"]["main_entry"]),
                         ("dip_buy", WEIGHTS["volume"]["dip_buy"]),
                         ("main_exit", WEIGHTS["volume"]["main_exit"])):
        for row in signals[kind]:
            out[row["code"]] = {"score": points, "evidence": [{
                "kind": kind, "signal": row["signal"],
                "reason": row["reason"], "points": points}]}
    return out


def _knowledge_refs(ids):
    refs = []
    for entry_id in ids:
        e = kb.get_entry(entry_id)
        if e:
            refs.append({"id": e["id"], "title": e["title"],
                         "category": e["category"], "core": e["core"]})
    return refs


def _pick(s, scored, knowledge_ids, fusion):
    market_score, reasons, risks = scored
    code = str(s.get("code") or "")
    breakdown = {"market": {"score": market_score, "missing": False,
                            "evidence": []}}
    total = market_score
    for part in ("news", "institution", "volume"):
        slot = fusion[part].get(code) or {"score": 0.0, "evidence": []}
        breakdown[part] = {"score": slot["score"],
                           "missing": fusion["missing"][part],
                           "evidence": slot["evidence"]}
        total += slot["score"]
    return {
        "symbol": s.get("symbol", ""), "code": code,
        "name": s.get("name", ""), "price": _f(s, "price"),
        "pct": round(_f(s, "pct"), 2), "amount": _f(s, "amount"),
        "turnover": round(_f(s, "turnover"), 2),
        "per": round(_f(s, "per"), 2), "pb": round(_f(s, "pb"), 2),
        "mktcap_yi": round(_f(s, "mktcap") / 1e4, 1),
        "score": round(total, 1), "breakdown": breakdown,
        "reasons": reasons, "risks": risks,
        "knowledge": _knowledge_refs(knowledge_ids),
    }


def build_picks(stocks, sectors=None, top=15, news_items=None,
                capital_maps=None, source_status=None, now=None):
    """Ranking over normalised rows (testable, no network).

    news_items / capital_maps are the fusion inputs; when a source is
    absent (None) its part scores 0 and is marked missing, never
    blocking the board. Volume signals derive from the snapshot."""
    valid = [s for s in stocks
             if _f(s, "price") > 0 and _f(s, "amount") > 0]
    fusion = {
        "news": news_scores(news_items, valid, now=now)
        if news_items is not None else {},
        "institution": {},
        "volume": volume_score_map(valid),
        "missing": {"news": news_items is None,
                    "institution": capital_maps is None,
                    "volume": False},
    }
    if capital_maps is not None:
        codes = set(capital_maps.get("institution") or {}) \
            | set(capital_maps.get("connect") or {}) \
            | set(capital_maps.get("block") or {})
        for code in codes:
            score, evidence = institution_score(code, capital_maps)
            if evidence:
                fusion["institution"][code] = {"score": score,
                                               "evidence": evidence}
    short, long_ = [], []
    for s in valid:
        scored = short_score(s)
        if scored and scored[0] > 0:
            short.append(_pick(s, scored, SHORT_KNOWLEDGE, fusion))
        scored = long_score(s)
        if scored and scored[0] > 0:
            long_.append(_pick(s, scored, LONG_KNOWLEDGE, fusion))
    short.sort(key=lambda x: -x["score"])
    long_.sort(key=lambda x: -x["score"])
    sector_strength = {"industry": [], "concept": []}
    for kind in sector_strength:
        rows = [v for v in (sectors or {}).values() if v.get("kind") == kind]
        rows.sort(key=lambda v: -_f(v, "pct"))
        sector_strength[kind] = [
            {"name": v.get("name", ""), "pct": round(_f(v, "pct"), 2),
             "leader": v.get("leader", ""),
             "leader_pct": round(_f(v, "leader_pct"), 2)}
            for v in rows[:5]]
    return {
        "stock_count": len(valid),
        "short": short[:top], "long": long_[:top],
        "sector_strength": sector_strength,
        "weights": WEIGHTS,
        "source_status": source_status or {
            "news": {"ok": news_items is not None, "errors": {}},
            "institution": {"ok": capital_maps is not None, "errors": {}},
            "volume": {"ok": True, "errors": {}},
        },
        "model": ("总分=行情分+新闻催化分+机构动向分+量价信号分。"
                  + WEIGHTS["market"]["label"] + "；"
                  + WEIGHTS["news"]["label"] + "；"
                  + WEIGHTS["institution"]["label"] + "；"
                  + WEIGHTS["volume"]["label"]
                  + "。任一数据源失败只缺该部分并标注，不拖垮整榜。"),
        "disclaimer": DISCLAIMER,
    }


def fetch_picks():
    # PR1: picks consume a validated snapshot, never a partial batch.
    raw, total = sina.fetch_symbol_list_checked("hs_a")
    report = snap.validate_snapshot(raw, expected_total=total)
    if not report["ok"]:
        raise RuntimeError(
            f"snapshot rejected {report['reasons']} "
            f"received={report['received']} expected={total}")
    stocks = snap.dedupe_rows(raw)

    def _sectors():
        industry, concept = sina.fetch_sectors()
        return {**industry, **concept}

    # Fusion inputs in parallel; each fails independently into a
    # missing part instead of failing the whole board. News uses
    # min_score=0 so clarification denials (vetoed to 0) still count.
    with ThreadPoolExecutor(max_workers=3) as ex:
        f_sectors = ex.submit(_sectors)
        f_news = ex.submit(news_src.fetch_all_news, 0)
        f_capital = ex.submit(cap.get_capital_maps, stocks)
        try:
            sectors = f_sectors.result(timeout=30)
        except Exception:
            logger.warning("sector fetch failed in picks", exc_info=True)
            sectors = {}
        news_items, news_status = None, {"ok": False, "errors": {}}
        try:
            items, errors = f_news.result(timeout=40)
            news_status = {"ok": bool(items) or len(errors) < 7,
                           "count": len(items), "errors": errors}
            if news_status["ok"]:
                # Stamp first-seen at fetch time (persisted value
                # wins) so scoring cannot use items before the
                # system actually saw them.
                from .. import database as _db
                _now = datetime.now(ZoneInfo("Asia/Shanghai")).strftime(
                    "%Y-%m-%d %H:%M:%S")
                for _it in items:
                    try:
                        _seen = _db.news_first_seen(_it.get("hash"))
                    except Exception:
                        _seen = None
                    _it["first_seen_at"] = (_seen
                                            or _it.get("first_seen_at")
                                            or _now)
            news_items = items if news_status["ok"] else None
        except Exception as e:
            news_status["errors"] = {"all": f"{type(e).__name__}: {e}"}
        capital_maps = None
        inst_status = {"ok": False, "errors": {}}
        try:
            maps = f_capital.result(timeout=60)
            inst_status = {"ok": "billboard" not in maps["errors"],
                           "trade_date": maps["trade_date"],
                           "errors": maps["errors"]}
            capital_maps = maps if inst_status["ok"] else None
        except Exception as e:
            inst_status["errors"] = {"all": f"{type(e).__name__}: {e}"}
    data = build_picks(
        stocks, sectors, news_items=news_items, capital_maps=capital_maps,
        source_status={"news": news_status, "institution": inst_status,
                       "volume": {"ok": True, "errors": {}}})
    data["snapshot"] = report
    data["updated_at"] = datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(
        timespec="seconds")
    data["stale"] = False
    return data


def get_picks(force=False):
    """Cached picks; on fetch failure serve stale cache if available."""
    with _lock:
        fresh = _cache["data"] and time.time() - _cache["ts"] < CACHE_TTL
        if fresh and not force:
            return _cache["data"]
        try:
            data = fetch_picks()
        except Exception:
            logger.warning("picks fetch failed", exc_info=True)
            if _cache["data"]:
                return {**_cache["data"], "stale": True}
            raise
        _cache.update(ts=time.time(), data=data)
        return data
