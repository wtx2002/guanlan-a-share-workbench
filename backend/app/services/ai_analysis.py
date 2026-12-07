"""AI 自动分析: knowledge-grounded rule scoring for short/long potential.

Transparent rule model distilled from the knowledge base (Livermore key
points, limit-up ladder, volume-price, Buffett circle of competence,
Fisher growth stocks, second-level thinking, FOMO and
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

Data: the collector's validated market snapshot (state.stocks /
sectors / snapshot, injected by the API layer or a snapshot_provider
so this module never imports state), 7-source news, Eastmoney
datacenter billboard/block trades. Only with no usable collector
snapshot does it pull its own validated batch/paginated quotes, and
the source is labelled either way. Batch quotes lack turnover/PE/PB/
market-cap; those fields are filled from the paginated node source
with per-field provenance (field_provenance: source + observed_at).
One research_as_of + snapshot_id govern board, card and replay:
evidence counts only from max(published_at, first_seen_at).
Cached 60s per snapshot.

Research aid only: not investment advice, never auto-trades.
"""
import logging
import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from ..sources import news as news_src
from ..sources import sina
from . import capital as cap
from . import evidence as ev
from . import knowledge as kb
from . import snapshot as snap

logger = logging.getLogger(__name__)

DISCLAIMER = ("AI自动分析为知识库规则驱动的透明评分模型，融合行情、"
              "新闻催化、机构动向与量价信号，仅供研究参考，非投资建议；"
              "不自动下单。传闻未证实只展示不加分，龙虎榜/大宗为盘后披露，"
              "量价信号为推断非真实账户数据。短线榜追高风险大，长线榜"
              "仅用单日估值与规模做估值初筛，未核查现金流/盈利质量、"
              "财报趋势与公司质地，同业/历史估值分位不可得。")

# Transparent fusion weights (shown on the page via the API payload).
WEIGHTS = {
    "news": {
        "window_hours": 24, "min_catalyst_score": 4,
        "points_per_score": 0.5, "per_item_cap": 6.0, "total_cap": 12.0,
        "credibility_multiplier": {"official": 1.0, "policy": 0.85,
                                   "local_policy": 0.8,
                                   "company": 0.9,
                                   "media": 0.7, "social": 0.3,
                                   "rumor_unverified": 0.25},
        "rumor_total_cap": 0.0,  # PR3: 传闻只展示不加机会分
        "clarification_penalty": -6.0,
        "clarification_floor": -8.0,
        "label": ("近24h关联新闻：催化分×0.5×可信度（公告1.0/互动易0.9/"
                  "央视政策0.85/地方政策0.8/媒体0.7/舆情0.3），单条封顶6、总封顶12，"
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
        "baseline_ratio_min": cap.VOLUME_RATIO_MIN,
        "label": ("量价推断：主力进场+5 / 低吸+3 / 主力撤离-7；"
                  "进场分须有历史同时间成交额基线且量比≥1.2倍，"
                  "无基线或量比不足不加进场分并明示；"
                  "撤离有基线时同样需量比≥1.2倍"),
    },
    "market": {
        "label": ("行情分沿用知识库规则：短线=动量+成交额+健康换手+贴近"
                  "日高（扣分歧/20cm追高）；长线=市值+流动性+PE/PB估值"
                  "初筛+温和上涨（剔ST/负PE/高估值/小市值；PE<15只是"
                  "估值初筛，未核查现金流/盈利质量）"),
    },
}

SCORING_VERSION = "guanlan-scoring-v2-20261203"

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


TZ = ZoneInfo("Asia/Shanghai")


def parse_research_as_of(value):
    """Parse an as_of value (datetime / 'YYYY-MM-DD HH:MM:SS' / ISO-T /
    date) into an aware Asia/Shanghai datetime; None if unparseable."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=TZ)
    text = str(value).strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text[:19], fmt).replace(tzinfo=TZ)
        except ValueError:
            continue
    return ev.parse_time(value)


def _research_moment(as_of=None, now=None):
    return (parse_research_as_of(as_of) or parse_research_as_of(now)
            or datetime.now(TZ))


# Batch quotes (collector fast path) have no turnover/PE/PB/mktcap;
# those come from the paginated node source (see sina.FIELD_SOURCES).
SUPPLEMENT_FIELDS = tuple(getattr(sina, "NODE_ONLY_FIELDS",
                                  ("turnover", "per", "pb", "mktcap",
                                   "nmc")))
QUOTE_FIELDS = ("price", "pct", "amount", "high", "low", "open",
                "prev_close")


def _field_missing(row, field):
    value = row.get(field)
    if value is None or value == "":
        return True
    # 0 is not a valid PE/PB/market-cap/turnover reading here; the
    # batch shape simply omits these keys, node rows use 0 for n/a.
    return field in SUPPLEMENT_FIELDS and _f(row, field) == 0


def enrich_missing_fields(stocks, supplement_rows=None,
                          primary_source="collector_snapshot",
                          supplement_source="sina_node_paginated",
                          primary_as_of=None, supplement_as_of=None,
                          snapshot_id=None,
                          supplement_snapshot_id=None):
    """Copy rows, fill missing turnover/PE/PB/mktcap from supplement
    rows (matched by symbol, then code), and stamp field_provenance
    per field: {source, observed_at, snapshot_id, status}. Primary
    quote fields keep the primary source/time; filled fields carry
    the supplement source/time; still-missing fields are labelled
    missing instead of silently posing as same-tick data."""
    supplement = {}
    for r in supplement_rows or []:
        if r.get("symbol"):
            supplement[str(r["symbol"])] = r
        if r.get("code"):
            supplement.setdefault(str(r["code"]), r)
    out = []
    for s in stocks or []:
        row = dict(s)
        prov = dict(row.get("field_provenance") or {})
        sup = supplement.get(str(row.get("symbol") or "")) \
            or supplement.get(str(row.get("code") or "")) or {}
        primary_time = (row.get("quote_time") or primary_as_of)
        for field in QUOTE_FIELDS:
            if field not in prov:
                prov[field] = {
                    "source": primary_source,
                    "observed_at": str(primary_time) if primary_time
                    else None,
                    "snapshot_id": snapshot_id,
                    "status": "missing" if _field_missing(row, field)
                    else "ok"}
        for field in SUPPLEMENT_FIELDS:
            if _field_missing(row, field) and sup \
                    and not _field_missing(sup, field):
                row[field] = sup[field]
                prov[field] = {
                    "source": supplement_source,
                    "observed_at": str(sup.get("quote_time")
                                       or supplement_as_of)
                    if (sup.get("quote_time") or supplement_as_of)
                    else None,
                    "snapshot_id": supplement_snapshot_id,
                    "status": "filled"}
                if sup.get("valuation_base_observed_at"):
                    # Value derived from the intraday valuation
                    # base + live price, not directly observed.
                    prov[field]["derived_from_valuation_base"] = True
                    prov[field]["base_observed_at"] = \
                        sup["valuation_base_observed_at"]
            elif field not in prov:
                prov[field] = {
                    "source": primary_source
                    if not _field_missing(row, field) else None,
                    "observed_at": str(primary_time)
                    if primary_time
                    and not _field_missing(row, field) else None,
                    "snapshot_id": snapshot_id
                    if not _field_missing(row, field) else None,
                    "status": "missing" if _field_missing(row, field)
                    else "ok"}
        row["field_provenance"] = prov
        out.append(row)
    return out


def _provenance_summary(stocks):
    summary = {}
    for field in QUOTE_FIELDS + SUPPLEMENT_FIELDS:
        sources, statuses, observed = set(), {}, set()
        for s in stocks or []:
            entry = (s.get("field_provenance") or {}).get(field) or {}
            if entry.get("source"):
                sources.add(entry["source"])
            status = entry.get("status") or "missing"
            statuses[status] = statuses.get(status, 0) + 1
            if entry.get("observed_at"):
                observed.add(str(entry["observed_at"]))
        summary[field] = {"sources": sorted(sources),
                          "status_counts": statuses,
                          "observed_at": sorted(observed)[-1]
                          if observed else None}
    return summary


# Long-board evidence honesty: the board screens on single-day
# valuation/size only. Cash-flow and earnings quality are NOT
# checked here, and peer/history percentiles are unavailable; say so
# on every long pick instead of implying a quality verdict.
LONG_MISSING_EVIDENCE = [
    "现金流质量未核查（经营现金流/自由现金流）",
    "盈利质量未核查（扣非净利润/应收与存货异常）",
    "同业估值分位不可得",
    "历史估值分位不可得",
]


def _long_financial_evidence(stock, moment=None, historical=False):
    provided = stock.get("financial_evidence")
    if isinstance(provided, dict) and provided.get("status") in (
            "ok", "已核查"):
        # Historical replay: financial evidence disclosed after the
        # research moment (or with no verifiable disclosure date)
        # exits the historical judgment instead of leaking in.
        disclosed = parse_research_as_of(
            provided.get("notice_date") or provided.get("available_at")
            or provided.get("disclosed_at"))
        if moment is not None and disclosed is not None \
                and disclosed.date() > moment.date():
            provided = None
        elif historical and disclosed is None:
            provided = None
    if isinstance(provided, dict) and provided.get("status") in (
            "ok", "已核查"):
        return ({"status": "ok", "state": "ok",
                 "detail": provided.get("detail", "已核查"),
                 "peer_percentile": provided.get(
                     "peer_percentile", "不可得"),
                 "history_percentile": provided.get(
                     "history_percentile", "不可得")},
                list(provided.get("missing_evidence")
                     or ["同业估值分位不可得", "历史估值分位不可得"]))
    return ({"status": "missing", "state": "missing",
             "detail": ("长线榜仅做估值初筛，未核查现金流/盈利质量；"
                        "同业/历史估值分位不可得"),
             "peer_percentile": "不可得",
             "history_percentile": "不可得"},
            list(LONG_MISSING_EVIDENCE))


# Injectable collector-snapshot provider (API layer registers one
# reading state; this module never imports state -> no cycle).
_snapshot_provider = None


def set_snapshot_provider(provider):
    """Register callable -> {stocks, sectors, snapshot} (or state-like
    object / tuple). Returns the previous provider."""
    global _snapshot_provider
    previous, _snapshot_provider = _snapshot_provider, provider
    return previous


def _normalise_bundle(bundle):
    """-> {stocks: list, sectors: dict, snapshot: report} or None if
    not a usable validated collector snapshot."""
    if bundle is None:
        return None
    if isinstance(bundle, (list, tuple)) and len(bundle) == 3:
        stocks, sectors, report = bundle
    elif isinstance(bundle, dict):
        stocks = bundle.get("stocks")
        sectors = bundle.get("sectors") or {}
        report = bundle.get("snapshot") or bundle.get("report")
    else:  # state-like object
        stocks = getattr(bundle, "stocks", None)
        sectors = getattr(bundle, "sectors", None) or {}
        report = getattr(bundle, "snapshot", None)
    if isinstance(stocks, dict):
        stocks = list(stocks.values())
    if not stocks or not isinstance(report, dict) \
            or not report.get("ok") or not report.get("snapshot_id"):
        return None
    return {"stocks": [dict(r) for r in stocks],
            "sectors": dict(sectors or {}),
            "snapshot": dict(report)}


def _collector_bundle(collector_snapshot=None, snapshot_provider=None):
    bundle = _normalise_bundle(collector_snapshot)
    if bundle is not None:
        return bundle
    provider = snapshot_provider or _snapshot_provider
    if provider is None:
        return None
    try:
        return _normalise_bundle(provider())
    except Exception:
        logger.warning("snapshot provider failed", exc_info=True)
        return None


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
    if pct >= 29.5 and lim >= 29.5:
        score -= 4
        risks.append("北交所30cm涨停追高风险，次日波动极大")
    elif pct >= 19.5 and lim <= 19.5:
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
        reasons.append(f"PE{per:.1f}估值初筛（PE<15，未核查现金流/"
                       "盈利质量）")
    elif per < 25:
        score += 10
        reasons.append(f"PE{per:.1f}估值初筛（未核查现金流/盈利质量）")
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
    risks.append("现金流/盈利质量未核查，同业/历史估值分位不可得")
    risks.append("长线须在能力圈内核查财报与护城河（费舍十五点）")
    return round(score, 1), reasons, risks


_CLARIFY_DENY = ("不存在", "不属实", "未涉及", "没有", "否认", "无相关",
                 "未开展", "尚未", "不涉及")


def _is_clarification_denial(text):
    return "澄清" in text and any(w in text for w in _CLARIFY_DENY)


def _news_linked_codes(item, name_to_code):
    from .symbols import linked_stock_codes
    codes = linked_stock_codes(item)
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


def news_scores(news_items, stocks, now=None, as_of=None,
                snapshot_id=None):
    """Per-code news catalyst score + evidence from last-24h items.

    Positive items need catalyst score >= min_catalyst_score; points =
    score * 0.5 * credibility multiplier, capped per item and in total;
    rumor_unverified contributions are additionally capped in aggregate
    and labelled 传闻未证实. Clarification denials subtract instead.
    as_of is the unified research moment: an item counts only from
    max(published_at, first_seen_at), so a 14:30-stamped item first
    seen 15:30 cannot score on a 15:00 board/replay.
    """
    w = WEIGHTS["news"]
    now = _research_moment(as_of, now)
    cutoff = now - timedelta(hours=w["window_hours"])
    name_to_code = {str(s.get("name") or ""): str(s.get("code") or "")
                    for s in stocks if s.get("name") and s.get("code")}
    per_code = {}
    # Filter by research moment FIRST, then dedupe among the
    # then-visible copies: deduping first could keep a copy first
    # seen after as_of and drop the visible one, making the score
    # depend on copy input order.
    visible = [item for item in news_items or []
               if (when := ev.effective_time(item)) is not None
               and cutoff <= when <= now]
    items = ev.link_clarifications(ev.dedupe_news(visible))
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
        credibility = item.get("credibility") or ""
        catalyst = _f(item, "score")
        if _is_clarification_denial(text):
            points, label = w["clarification_penalty"], "澄清否认"
        elif credibility == "rumor_unverified" and \
                catalyst >= w["min_catalyst_score"]:
            points, label = 0.0, "传闻未证实"  # 展示标注，不加机会分
        elif credibility not in w["credibility_multiplier"] and \
                catalyst >= w["min_catalyst_score"]:
            # Unknown/missing credibility: shown labelled, zero
            # opportunity points (never default to media weight).
            points, label = 0.0, "未标注来源"
        elif catalyst >= w["min_catalyst_score"]:
            mult = w["credibility_multiplier"][credibility]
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
            entry = ev.evidence_item(item, points,
                                     snapshot_id=snapshot_id)
            entry["available_at"] = when.isoformat(timespec="seconds")
            entry["research_as_of"] = now.isoformat(timespec="seconds")
            slot["evidence"].append(entry)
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


def volume_score_map(stocks, baseline=None, sectors=None):
    """量价信号分 per code from the snapshot (inference, not accounts).

    baseline/sectors pass through to capital.volume_signals. The
    board's 进场 points require a historical same-time baseline with
    volume ratio >= 1.2: a 0.5x stock scores 0, and so does an
    entry-shaped stock with no baseline at all (labelled missing,
    never dressed up as real volume expansion)."""
    signals = cap.volume_signals(stocks, top=100000, baseline=baseline,
                                 sectors=sectors,
                                 include_rejected=True)
    out = {}
    for kind, points in (("main_entry", WEIGHTS["volume"]["main_entry"]),
                         ("dip_buy", WEIGHTS["volume"]["dip_buy"]),
                         ("main_exit", WEIGHTS["volume"]["main_exit"])):
        for row in signals[kind]:
            if kind == "main_entry" and not row.get(
                    "is_volume_expansion"):
                ratio = row.get("volume_ratio")
                out[row["code"]] = {
                    "score": 0.0, "missing": ratio is None,
                    "evidence": [{
                        "kind": "main_entry_unconfirmed",
                        "signal": "进场形态未确认（不加分）",
                        "reason": (
                            f"同时间基线量比{ratio:.2f}倍"
                            f"<{cap.VOLUME_RATIO_MIN}倍，不加进场分"
                            if ratio is not None else
                            "无历史同时间成交额基线，量比不可核，"
                            "不加进场分"),
                        "points": 0.0, "volume_ratio": ratio,
                        "volume_ratio_threshold":
                            row.get("volume_ratio_threshold"),
                        "volume_basis": row.get("volume_basis"),
                        "is_volume_expansion":
                            row.get("is_volume_expansion"),
                        "relative_strength":
                            row.get("relative_strength"),
                        "sector_pct": row.get("sector_pct"),
                        "sector_name": row.get("sector_name"),
                        "near_high": row.get("near_high"),
                        "distance_to_high_pct":
                            row.get("distance_to_high_pct"),
                        "high_pct": row.get("high_pct"),
                        "fade_pp": row.get("fade_pp")}]}
                continue
            out[row["code"]] = {"score": points, "evidence": [{
                "kind": kind, "signal": row["signal"],
                "reason": row["reason"], "points": points,
                "volume_ratio": row.get("volume_ratio"),
                "volume_ratio_threshold":
                    row.get("volume_ratio_threshold"),
                "volume_basis": row.get("volume_basis"),
                "is_volume_expansion": row.get("is_volume_expansion"),
                "relative_strength": row.get("relative_strength"),
                "sector_pct": row.get("sector_pct"),
                "sector_name": row.get("sector_name"),
                "near_high": row.get("near_high"),
                "distance_to_high_pct":
                    row.get("distance_to_high_pct"),
                "high_pct": row.get("high_pct"),
                "fade_pp": row.get("fade_pp")}]}
    for row in signals.get("main_entry_rejected") or []:
        if row["code"] in out:
            continue
        ratio = row.get("volume_ratio")
        out[row["code"]] = {
            "score": 0.0, "missing": False,
            "evidence": [{
                "kind": "main_entry_unconfirmed",
                "signal": "进场形态未确认（不加分）",
                "reason": (f"同时间基线量比{ratio:.2f}倍"
                           f"<{cap.VOLUME_RATIO_MIN}倍，不加进场分"),
                "points": 0.0, "volume_ratio": ratio,
                "volume_ratio_threshold":
                    row.get("volume_ratio_threshold"),
                "volume_basis": row.get("volume_basis"),
                "is_volume_expansion": row.get("is_volume_expansion"),
                "relative_strength": row.get("relative_strength"),
                "sector_pct": row.get("sector_pct"),
                "sector_name": row.get("sector_name"),
                "near_high": row.get("near_high"),
                "distance_to_high_pct":
                    row.get("distance_to_high_pct"),
                "high_pct": row.get("high_pct"),
                "fade_pp": row.get("fade_pp")}]}
    return out


def _knowledge_refs(ids):
    refs = []
    for entry_id in ids:
        e = kb.get_entry(entry_id)
        if e:
            refs.append({"id": e["id"], "title": e["title"],
                         "category": e["category"], "core": e["core"]})
    return refs


def _pick(s, scored, knowledge_ids, fusion, board="short",
          snapshot_id=None, research_as_of=None, moment=None,
          historical=False):
    market_score, reasons, risks = scored
    code = str(s.get("code") or "")
    breakdown = {"market": {"score": market_score, "missing": False,
                            "evidence": []}}
    total = market_score
    for part in ("news", "institution", "volume"):
        slot = fusion[part].get(code) or {"score": 0.0, "evidence": []}
        breakdown[part] = {"score": slot["score"],
                           "missing": bool(
                               fusion["missing"][part]
                               or slot.get("missing")),
                           "evidence": slot["evidence"]}
        total += slot["score"]
    pick = {
        "symbol": s.get("symbol", ""), "code": code,
        "name": s.get("name", ""), "price": _f(s, "price"),
        "pct": round(_f(s, "pct"), 2), "amount": _f(s, "amount"),
        "turnover": round(_f(s, "turnover"), 2),
        "per": round(_f(s, "per"), 2), "pb": round(_f(s, "pb"), 2),
        "mktcap_yi": round(_f(s, "mktcap") / 1e4, 1),
        "score": round(total, 1), "breakdown": breakdown,
        "reasons": reasons, "risks": risks,
        "knowledge": _knowledge_refs(knowledge_ids),
        "snapshot_id": snapshot_id,
        "research_as_of": research_as_of,
        "field_provenance": s.get("field_provenance") or {},
    }
    if board == "long":
        financial_evidence, missing = _long_financial_evidence(
            s, moment=moment, historical=historical)
        pick["financial_evidence"] = financial_evidence
        pick["missing_evidence"] = missing
    return pick


def capital_available_at(capital_maps, moment, historical=False):
    """(ok, reason): institution/block data is post-close disclosure.

    A record for trade_date T is only usable from T evening
    (available_at/disclosed_at when supplied, else T 18:00), so a
    12-01 replay never scores 12-03 institution records. In
    historical mode a map with no verifiable trade_date exits the
    historical scoring instead of being assumed visible."""
    if not capital_maps:
        return False, "institution_missing"
    disclosed = parse_research_as_of(
        capital_maps.get("available_at")
        or capital_maps.get("disclosed_at"))
    if disclosed is not None:
        return (disclosed <= moment,
                None if disclosed <= moment
                else f"institution_disclosed_{disclosed.date()}"
                     f"_after_as_of")
    trade_date = parse_research_as_of(capital_maps.get("trade_date"))
    if trade_date is None:
        return (not historical,
                None if not historical
                else "institution_no_historical_version")
    available = trade_date.replace(hour=18, minute=0, second=0)
    if available <= moment:
        return True, None
    return False, (f"institution_trade_date_{trade_date.date()}"
                   f"_disclosed_after_as_of")


def _sectors_as_of(sectors, moment, historical=False,
                   sectors_verified=False):
    """Sector rows usable at the research moment. Rows timestamped
    after the moment are dropped; in historical mode unverified
    sector tables (no timestamp, not from the cutoff snapshot)
    exit instead of leaking current sector strength into replay."""
    if not sectors:
        return {}, None
    out, dropped = {}, 0
    for key, row in (sectors or {}).items():
        if not isinstance(row, dict):
            continue
        stamp = parse_research_as_of(
            row.get("quote_time") or row.get("as_of")
            or row.get("observed_at") or row.get("time"))
        if stamp is not None and stamp > moment:
            dropped += 1
            continue
        if historical and stamp is None and not sectors_verified:
            dropped += 1
            continue
        out[key] = row
    reason = ("sector_no_historical_version" if dropped and not out
              else None)
    return out, reason


def long_risk_screen(stock, summary):
    """轻量排雷 for long Top30 pool. Red lines exclude, yellow heavy
    penalty, missing core data downgrades. summary is a real
    disclosed financial summary or None."""
    name = str(stock.get("name") or "")
    if _is_st(name):
        return {"verdict": "exclude", "penalty": 0,
                "reasons": ["ST/退市风险红线"]}
    if not summary:
        return {"verdict": "downgrade", "penalty": 8,
                "reasons": ["财务摘要无数据，观察降级扣8分"]}
    reasons, penalty, exclude = [], 0, False
    deducted = summary.get("deducted_profit")
    net = summary.get("net_profit")
    ocf = summary.get("ocf")
    goodwill = summary.get("goodwill_ratio_pct")
    debt = summary.get("debt_ratio_pct")
    if deducted is not None and deducted < 0:
        exclude = True
        reasons.append("扣非净利润为负（红线）")
    if goodwill is not None and goodwill > 50:
        exclude = True
        reasons.append(f"商誉/净资产{goodwill:.0f}%>50%（红线）")
    elif goodwill is not None and goodwill > 30:
        penalty += 10
        reasons.append(f"商誉/净资产{goodwill:.0f}%>30%扣10分")
    if ocf is not None and net and net > 0 and ocf < 0:
        penalty += 12
        reasons.append("经营现金流为负而净利为正扣12分")
    elif ocf is not None and net and net > 0 and ocf / net < 0.5:
        penalty += 6
        reasons.append("经营现金流/净利<0.5扣6分")
    cal = summary.get("cash_and_loans") or {}
    money, assets = cal.get("money"), cal.get("total_assets")
    loans = (cal.get("short_loan") or 0) + (cal.get("long_loan") or 0)
    if money and assets and loans:
        if money / assets > 0.2 and loans / assets > 0.2:
            penalty += 10
            reasons.append("存贷双高（货币资金与有息负债均>总资产20%）扣10分")
    if debt is not None and debt > 80:
        penalty += 8
        reasons.append(f"资产负债率{debt:.0f}%>80%扣8分")
    growth = summary.get("deducted_growth_pct")
    if growth is not None and growth < -30:
        penalty += 8
        reasons.append(f"扣非增速{growth:.0f}%<-30%扣8分")
    missing = [label for label, value in (
        ("扣非净利", deducted), ("经营现金流", ocf),
        ("商誉占比", goodwill)) if value is None]
    if missing:
        penalty += 4
        reasons.append("核心字段缺失（" + "/".join(missing) + "）降级扣4分")
    if exclude:
        return {"verdict": "exclude", "penalty": penalty,
                "reasons": reasons}
    return {"verdict": "penalty" if penalty else "pass",
            "penalty": penalty, "reasons": reasons or ["轻量排雷通过"]}


def resonance_map(stocks, sectors, sector_members):
    """code -> resonance slot from real constituent membership.

    Score only when >=2 limit-up stocks share a sector the stock
    belongs to: min(8, 2*同板块涨停家数). No membership = missing."""
    from .anomaly import is_limit_up
    limit_codes = {str(s.get("code")) for s in stocks if is_limit_up(s)}
    sector_limit = {}
    members_by_sector = {}
    for code, sector_codes in (sector_members or {}).items():
        for scode in sector_codes or []:
            members_by_sector.setdefault(scode, set()).add(code)
    for scode, members in members_by_sector.items():
        sector_limit[scode] = len(members & limit_codes)
    out = {}
    for s in stocks:
        code = str(s.get("code") or "")
        member_of = (sector_members or {}).get(code)
        if not member_of:
            out[code] = {"score": 0.0, "missing": True, "evidence": []}
            continue
        best = None
        for scode in member_of:
            count = sector_limit.get(scode, 0)
            sector = (sectors or {}).get(scode) or {}
            if best is None or count > best[0]:
                best = (count, scode, sector)
        count, scode, sector = best
        score = float(min(8, 2 * count)) if count >= 2 else 0.0
        out[code] = {
            "score": score, "missing": False,
            "evidence": [{
                "kind": "sector_resonance", "sector_code": scode,
                "sector_name": sector.get("name"),
                "sector_pct": sector.get("pct"),
                "sector_limit_up_count": count,
                "signal": (f"同板块涨停{count}家共振+{score:.0f}分"
                           if score else
                           f"同板块涨停{count}家，未达共振门槛（≥2）")}]}
    return out


def build_picks(stocks, sectors=None, top=15, news_items=None,
                capital_maps=None, source_status=None, now=None,
                as_of=None, snapshot_id=None, baseline=None,
                snapshot_source=None, historical=None,
                sectors_verified=False, financial_summaries=None,
                sector_members=None, board_map=None,
                sentiment_temperature=None, sentiment_date=None):
    """Ranking over normalised rows (testable, no network).

    news_items / capital_maps are the fusion inputs; when a source is
    absent (None) its part scores 0 and is marked missing, never
    blocking the board. Volume signals derive from the snapshot.
    as_of/snapshot_id are the unified research moment + quote
    snapshot shared with card/replay: news scores only evidence
    available by max(published, first_seen) <= as_of, and both are
    echoed as research_as_of/snapshot_id (top level and per pick)."""
    moment = _research_moment(as_of, now)
    if historical is None:
        # An explicit as_of is a replay claim: unverifiable
        # institution/sector/financial versions exit its scoring.
        historical = as_of is not None
    research_as_of = moment.isoformat(timespec="seconds")
    sectors, sector_gate_reason = _sectors_as_of(
        sectors, moment, historical=historical,
        sectors_verified=sectors_verified)
    capital_ok, capital_gate_reason = capital_available_at(
        capital_maps, moment, historical=historical) \
        if capital_maps is not None else (False, None)
    valid = [s for s in stocks
             if _f(s, "price") > 0 and _f(s, "amount") > 0]
    # Stamp provenance on copies; rows already enriched keep theirs.
    valid = enrich_missing_fields(
        valid, primary_source=snapshot_source or "provided_snapshot",
        primary_as_of=research_as_of, snapshot_id=snapshot_id)
    fusion = {
        "news": news_scores(news_items, valid, now=moment,
                            as_of=moment, snapshot_id=snapshot_id)
        if news_items is not None else {},
        "institution": {},
        "volume": volume_score_map(valid, baseline=baseline,
                                   sectors=sectors),
        "missing": {"news": news_items is None,
                    "institution": not capital_ok,
                    "volume": False},
    }
    if capital_maps is not None and capital_ok:
        codes = set(capital_maps.get("institution") or {}) \
            | set(capital_maps.get("connect") or {}) \
            | set(capital_maps.get("block") or {})
        for code in codes:
            score, evidence = institution_score(code, capital_maps)
            if evidence:
                fusion["institution"][code] = {"score": score,
                                               "evidence": evidence}
    resonance = resonance_map(valid, sectors, sector_members)
    short, long_ = [], []
    for s in valid:
        scored = short_score(s)
        if scored and scored[0] > 0:
            pick = _pick(s, scored, SHORT_KNOWLEDGE, fusion,
                         board="short", snapshot_id=snapshot_id,
                         research_as_of=research_as_of,
                         moment=moment, historical=historical)
            slot = resonance.get(pick["code"]) or {
                "score": 0.0, "missing": True, "evidence": []}
            pick["breakdown"]["resonance"] = slot
            pick["score"] = round(pick["score"] + slot["score"], 1)
            short.append(pick)
        scored = long_score(s)
        if scored and scored[0] > 0:
            long_.append(_pick(s, scored, LONG_KNOWLEDGE, fusion,
                               board="long", snapshot_id=snapshot_id,
                               research_as_of=research_as_of,
                               moment=moment, historical=historical))
    short.sort(key=lambda x: -x["score"])
    # 情绪温度过滤: ice raises the short-board entry bar.
    if sentiment_temperature is None:
        sentiment_gate = {"temperature": None, "date": sentiment_date,
                          "threshold": None, "filtered": 0,
                          "note": "情绪温度无数据，不设门槛（明示）"}
    else:
        temp = float(sentiment_temperature)
        threshold = 45 if temp < 20 else 35 if temp < 35 else None
        before = len(short)
        if threshold is not None:
            short = [p for p in short if p["score"] >= threshold]
        sentiment_gate = {
            "temperature": temp, "date": sentiment_date,
            "threshold": threshold, "filtered": before - len(short),
            "note": ("冰点（温度<20）短线入选门槛45分" if temp < 20 else
                     "偏冷（20≤温度<35）短线入选门槛35分" if temp < 35
                     else "温度≥35，不额外设门槛")}
    long_.sort(key=lambda x: -x["score"])
    # 长线Top30轻量排雷前置: red-line exclude, penalty re-rank.
    long_pool = long_[:30]
    by_code = {str(s.get("code")): s for s in valid}
    industry_median = None
    if board_map:
        from .valuation import industry_median
    long_excluded = []
    for pick in long_pool:
        summary = (financial_summaries or {}).get(pick["code"])
        screen = long_risk_screen(by_code.get(pick["code"]) or {},
                                  summary)
        pick["risk_screen"] = {
            **screen,
            "report_name": (summary or {}).get("report_name"),
            "notice_date": (summary or {}).get("notice_date")}
        if screen["verdict"] == "exclude":
            long_excluded.append({
                "code": pick["code"], "name": pick["name"],
                "score_before": pick["score"],
                "reasons": screen["reasons"]})
        else:
            pick["score"] = round(
                max(0.0, pick["score"] - screen["penalty"]), 1)
            if screen["penalty"]:
                pick["risks"] = list(pick["risks"]) + screen["reasons"]
        # 同板块估值坐标（中位数偏离）when mapping available.
        # Reuse by_code instead of rebuilding it per pick.
        if board_map:
            pick["valuation_coordinate"] = industry_median(
                pick["code"], by_code, board_map)
    long_kept = [p for p in long_pool
                 if p["risk_screen"]["verdict"] != "exclude"]
    long_kept.sort(key=lambda x: -x["score"])
    long_risk_meta = {
        "pool": len(long_pool), "excluded": len(long_excluded),
        "financial_found": sum(
            1 for p in long_pool
            if (financial_summaries or {}).get(p["code"])),
        "note": "长线先取Top30候选池做轻量排雷（红线剔除/黄线重扣/"
                "缺数据降级扣分），再输出Top15；剔除后不足15只不从"
                "池外补位冒充已排雷"}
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
        "short": short[:top], "long": long_kept[:top],
        "long_excluded": long_excluded,
        "long_risk_screen": long_risk_meta,
        "sentiment_gate": sentiment_gate,
        "sector_strength": sector_strength,
        "research_as_of": research_as_of,
        "as_of": research_as_of,
        "scoring_version": SCORING_VERSION,
        "snapshot_id": snapshot_id,
        "snapshot_source": snapshot_source,
        "insufficient_data": False,
        "data_status": "ok",
        "field_provenance": _provenance_summary(valid),
        "weights": WEIGHTS,
        "as_of_gates": {
            "historical": historical,
            "institution": {"ok": capital_ok,
                            "reason": capital_gate_reason,
                            "trade_date": (capital_maps or {}).get(
                                "trade_date")},
            "sector": {"ok": bool(sectors),
                       "reason": sector_gate_reason},
            "volume_baseline": {
                "loaded": bool(baseline),
                "codes": len(baseline or {}),
                "note": ("历史同时间成交额基线已加载"
                         if baseline else
                         "无历史同时间成交额基线，不加进场分")}},
        "source_status": source_status or {
            "news": {"ok": news_items is not None, "errors": {}},
            "institution": {"ok": capital_maps is not None, "errors": {}},
            "volume": {"ok": True, "errors": {}},
        },
        "model": ("总分=行情分+新闻催化分+机构动向分+量价信号分"
                  "+短线板块共振分（同板块涨停≥2家，封顶8）。"
                  + WEIGHTS["market"]["label"] + "；"
                  + WEIGHTS["news"]["label"] + "；"
                  + WEIGHTS["institution"]["label"] + "；"
                  + WEIGHTS["volume"]["label"]
                  + "。任一数据源失败只缺该部分并标注，不拖垮整榜。"),
        "disclaimer": DISCLAIMER,
    }


def _needs_supplement(stocks):
    """Batch-shaped rows omit turnover/PE/PB/mktcap keys entirely."""
    if not stocks:
        return False
    missing = sum(1 for s in stocks
                  if any(f not in s or s.get(f) is None
                         for f in SUPPLEMENT_FIELDS))
    return missing > len(stocks) * 0.1


# ---- intraday valuation-base cache (Phase 3) ----
# The paginated node listing (~56 pages) used to be re-crawled on
# every 60s board refresh just to fill turnover/PE/PB/mktcap. Those
# fields are linear in price given static intraday bases (share
# counts, trailing earnings, book value), so the node rows are
# fetched once per calendar day as the valuation base and later
# boards derive: mktcap/nmc/per/pb scale by live_price/base_price;
# turnover = live volume / float shares (float shares =
# nmc_wan*1e4/base_price), falling back to amount/(price*float
# shares) (VWAP approximation) when the batch row has no volume.
# 口径: derived values assume no intraday share-count/earnings/book
# change (true barring a same-day corporate action taking effect
# after the base fetch; the base is refreshed next calendar day).
# First fetch of the day returns the observed rows as-is; derived
# fills carry field_provenance.derived_from_valuation_base +
# base_observed_at so they never pose as direct observations.
VALUATION_BASE_NOTE = (
    "估值基数日内缓存：当日首次分页拉取新浪节点为基数"
    "（总/流通股本、利润与净资产基数日内静态），其后市值/PE/PB"
    "按实时价/基数价等比推算，换手=实时成交量/流通股本"
    "（无量时以成交额/(价×流通股本)近似）；推算值在"
    "field_provenance标注derived_from_valuation_base与基数时点")
_valuation_base = {"date": None, "rows": None, "observed_at": None}
_valuation_lock = threading.Lock()


def reset_valuation_base_cache():
    with _valuation_lock:
        _valuation_base.update(date=None, rows=None, observed_at=None)


def derive_valuation_rows(base_rows, live_stocks,
                          base_observed_at=None):
    """Supplement-shaped rows derived from the valuation base and
    live prices (pure; see VALUATION_BASE_NOTE for 口径). Rows whose
    base or live price is unusable keep the base values as-is."""
    live = {}
    for s in live_stocks or []:
        if s.get("symbol"):
            live[str(s["symbol"])] = s
        if s.get("code"):
            live.setdefault(str(s["code"]), s)
    out = []
    for base in base_rows or []:
        row = dict(base)
        hit = live.get(str(base.get("symbol") or "")) \
            or live.get(str(base.get("code") or "")) or {}
        base_price, live_price = _f(base, "price"), _f(hit, "price")
        if base_price > 0 and live_price > 0:
            ratio = live_price / base_price
            for field in ("per", "pb", "mktcap", "nmc"):
                if _f(base, field) != 0:
                    row[field] = _f(base, field) * ratio
            float_shares = (_f(base, "nmc") * 1e4 / base_price
                            if _f(base, "nmc") > 0 else 0.0)
            if float_shares > 0:
                volume, amount = _f(hit, "volume"), _f(hit, "amount")
                if volume > 0:
                    row["turnover"] = volume / float_shares * 100
                elif amount > 0:
                    row["turnover"] = \
                        amount / (live_price * float_shares) * 100
                else:
                    row["turnover"] = 0.0
            row["price"] = live_price
            if hit.get("quote_time"):
                row["quote_time"] = hit["quote_time"]
            if base_observed_at:
                row["valuation_base_observed_at"] = base_observed_at
        out.append(row)
    return out


def _fetch_supplement(stocks, now=None):
    """Paginated node rows to fill batch-missing fields, or (None,
    status). Once per calendar day this is the observed paginated
    listing (cached as the valuation base); later boards the same
    day derive from the base + live prices instead of re-crawling
    ~56 pages every 60s. Failure degrades to labelled-missing
    fields, never to fabricated values and never blocks the board;
    a failed fetch is not cached, so the next board retries."""
    if not _needs_supplement(stocks):
        return None, {"ok": True, "needed": False, "errors": {}}
    moment = now or datetime.now(TZ)
    today = moment.date().isoformat()
    with _valuation_lock:
        cached = (_valuation_base["rows"]
                  if _valuation_base["date"] == today else None)
        observed_at = _valuation_base["observed_at"]
    if cached:
        rows = derive_valuation_rows(cached, stocks,
                                     base_observed_at=observed_at)
        return rows, {"ok": True, "needed": True, "count": len(rows),
                      "source": "sina_node_paginated", "errors": {},
                      "valuation_base": {
                          "cached": True, "derived": True,
                          "base_date": today,
                          "base_observed_at": observed_at,
                          "note": VALUATION_BASE_NOTE}}
    try:
        rows, _total = sina.fetch_symbol_list_checked("hs_a")
    except Exception as e:
        logger.warning("supplement fetch failed in picks",
                       exc_info=True)
        return None, {"ok": False, "needed": True,
                      "source": "sina_node_paginated",
                      "errors": {"supplement":
                                 f"{type(e).__name__}: {e}"}}
    observed_at = moment.isoformat(timespec="seconds")
    with _valuation_lock:
        _valuation_base.update(date=today,
                               rows=[dict(r) for r in rows],
                               observed_at=observed_at)
    return rows, {"ok": True, "needed": True, "count": len(rows),
                  "source": "sina_node_paginated", "errors": {},
                  "valuation_base": {
                      "cached": False, "derived": False,
                      "base_date": today,
                      "base_observed_at": observed_at,
                      "note": VALUATION_BASE_NOTE}}


def _own_validated_snapshot():
    """No usable collector snapshot: own validated batch quotes when
    a symbol cache exists, else validated paginated listing.
    Returns (stocks, report, snapshot_source); a partial/rejected
    batch never poses as the full market (PR1)."""
    symbols = None
    try:
        from .. import database as _db
        symbols, _cache_ts = _db.load_symbols()
    except Exception:
        logger.warning("symbol cache load failed in picks",
                       exc_info=True)
    if symbols:
        try:
            rows = sina.fetch_quotes_batch(symbols)
            report = snap.validate_snapshot(
                rows, expected_symbols=symbols,
                collected_at=datetime.now(TZ))
            if report["ok"]:
                return (snap.dedupe_rows(rows), report,
                        "sina_hq_batch_validated")
            logger.warning("picks batch snapshot rejected %s, "
                           "paginated fallback", report["reasons"])
        except Exception:
            logger.warning("picks batch quotes failed, paginated "
                           "fallback", exc_info=True)
    raw, total = sina.fetch_symbol_list_checked("hs_a")
    report = snap.validate_snapshot(raw, expected_total=total)
    if not report["ok"]:
        raise RuntimeError(
            f"snapshot rejected {report['reasons']} "
            f"received={report['received']} expected={total}")
    return (snap.dedupe_rows(raw), report,
            "sina_node_paginated_validated")


def insufficient_data_picks(as_of=None, reason=""):
    """Explicit no-data board for an as_of replay with no snapshot
    at/before the cutoff: empty boards + insufficient_data, never
    current quotes dressed up as historical ones."""
    moment = _research_moment(as_of)
    research_as_of = moment.isoformat(timespec="seconds")
    message = (reason or "无as_of截点及之前的历史行情快照，"
               "无法回放（insufficient_data）；不以当前行情冒充")
    return {
        "stock_count": 0, "short": [], "long": [],
        "sector_strength": {"industry": [], "concept": []},
        "research_as_of": research_as_of, "as_of": research_as_of,
        "scoring_version": SCORING_VERSION,
        "snapshot_id": None, "snapshot": None,
        "snapshot_source": None, "sector_source": None,
        "insufficient_data": True, "data_status": "insufficient_data",
        "message": message, "as_of_note": message,
        "field_provenance": {},
        "supplement_status": {"ok": True, "needed": False,
                              "skipped": True,
                              "reason": "insufficient_data",
                              "errors": {}},
        "weights": WEIGHTS,
        "source_status": {
            "news": {"ok": False, "errors": {}},
            "institution": {"ok": False, "errors": {}},
            "volume": {"ok": False, "errors": {}},
            "supplement": {"ok": True, "skipped": True, "errors": {}},
            "sector": {"ok": False, "source": None, "errors": {}}},
        "model": message, "disclaimer": DISCLAIMER,
        "updated_at": datetime.now(TZ).isoformat(timespec="seconds"),
        "stale": False,
    }


def _gap_inputs(stocks, sectors, moment, historical):
    """Real inputs for 排雷/共振/情绪过滤; each degrades labelled.

    The financial / board-mapping / sector-member legs fetch in
    parallel: sequentially they dominated cold picks latency
    (board mapping alone is a ~6k-row report). Assembly order is
    fixed, so results are deterministic."""
    out = {"financial_summaries": None, "sector_members": None,
           "board_map": None, "sentiment_temperature": None,
           "sentiment_date": None}

    def financial_leg():
        from . import datacenter
        candidates = []
        for s in stocks:
            scored = long_score(s)
            if scored and scored[0] > 0:
                candidates.append((scored[0], str(s.get("code"))))
        candidates.sort(reverse=True)
        codes = [c for _, c in candidates[:30]]
        if not codes:
            return None
        summaries, _meta = datacenter.financial_summaries(
            codes, as_of=moment.date().isoformat(),
            with_balance=True)
        return summaries

    def board_leg():
        if historical:
            return None
        from . import datacenter
        mapping, meta = datacenter.board_mapping()
        return mapping if meta.get("ok") else None

    def members_leg():
        if historical or not sectors:
            return None
        from . import boards as boards_svc
        strong = sorted(
            sectors.items(), key=lambda kv: -_f(kv[1], "pct"))[:12]
        with ThreadPoolExecutor(max_workers=4) as ex:
            futures = {scode: ex.submit(
                boards_svc.get_constituents, scode)
                for scode, _row in strong}
            members = {}
            for scode, _row in strong:
                try:
                    result = futures[scode].result()
                except Exception:  # noqa: BLE001 - per-board degrade
                    continue
                for row in result.get("items") or []:
                    code = str(row.get("code") or "")
                    if code:
                        members.setdefault(code, []).append(scode)
        return members or None

    with ThreadPoolExecutor(max_workers=3) as ex:
        legs = {"financial_summaries": ex.submit(financial_leg),
                "board_map": ex.submit(board_leg),
                "sector_members": ex.submit(members_leg)}
        for key, fut in legs.items():
            try:
                out[key] = fut.result()
            except Exception:  # noqa: BLE001 - labelled degradation
                logger.warning("gap input %s failed", key,
                               exc_info=True)
    try:
        from .. import database as _db
        rows = _db.sentiment_rows_with_codes(days=10)
        usable = [r for r in rows
                  if str(r.get("date")) <= moment.date().isoformat()]
        if usable:
            latest = usable[-1]
            age = (moment.date()
                   - datetime.fromisoformat(
                       str(latest["date"])).date()).days
            if age <= 5:
                out["sentiment_temperature"] = latest.get("temperature")
                out["sentiment_date"] = latest.get("date")
    except Exception:
        logger.warning("sentiment gate input failed", exc_info=True)
    return out


def fetch_picks(as_of=None, snapshot_id=None, snapshot_provider=None,
                collector_snapshot=None, baseline=None,
                strict_as_of=False):
    """Board over one quote snapshot at one research moment.

    Prefers the collector's validated snapshot (collector_snapshot
    bundle from the API layer, or the injected snapshot_provider):
    the board no longer re-pulls paginated quotes when the collector
    already holds a validated full market. Only with no usable
    collector snapshot does it pull its own validated batch/paginated
    quotes. Either way snapshot_source labels the origin, missing
    turnover/PE/PB/mktcap are filled from the paginated node source
    with per-field provenance, and news evidence counts only from
    max(published, first_seen) <= research_as_of.

    strict_as_of (API replay): a bundle whose quote_time is after
    the cutoff is unusable; fall back to the nearest persisted
    market_snapshots bundle at/before the cutoff, else return
    insufficient_data instead of pulling current quotes. The
    supplement fill is likewise skipped in replay when it would be
    observed after the cutoff (fields stay labelled missing)."""
    moment = _research_moment(as_of)
    bundle = _collector_bundle(collector_snapshot, snapshot_provider)
    if strict_as_of and bundle is not None:
        bundle_qt = parse_research_as_of(
            bundle["snapshot"].get("quote_time"))
        if bundle_qt is None or bundle_qt > moment:
            bundle = None  # post-cutoff quotes cannot replay
    if strict_as_of and bundle is None:
        try:
            from .. import database as _db
            bundle = _normalise_bundle(
                _db.get_market_snapshot_as_of(moment))
        except Exception:
            logger.warning("historical snapshot lookup failed",
                           exc_info=True)
            bundle = None
        if bundle is None:
            return insufficient_data_picks(moment)
    if bundle is not None:
        stocks_raw = bundle["stocks"]
        sectors_bundle = bundle["sectors"]
        report = bundle["snapshot"]
        snapshot_source = report.get("snapshot_source") \
            or "collector_snapshot"
    else:
        stocks_raw, report, snapshot_source = _own_validated_snapshot()
        sectors_bundle = {}
    actual_snapshot_id = report.get("snapshot_id")
    # Replay supplement guard: paginated fill observed now would be
    # post-cutoff data posing as cutoff fields; skip and label
    # missing instead (120s tolerance for live as_of=now queries).
    historical = bool(
        strict_as_of
        or (as_of is not None
            and moment < datetime.now(TZ) - timedelta(seconds=120)))
    skip_supplement = (
        (strict_as_of or snapshot_source == "market_snapshots_db")
        and moment < datetime.now(TZ) - timedelta(seconds=120))
    # Default entry loads the historical same-time amount baseline
    # itself (prior dates only, from persisted snapshots); callers
    # no longer have to inject it for the volume-ratio gate to bite.
    baseline_meta = {"source": "provided", "codes": len(baseline or {})}
    if baseline is None:
        try:
            from .. import database as _db
            baseline, baseline_meta = \
                _db.same_time_amount_baseline(moment)
            if not baseline:
                baseline = None
        except Exception:
            logger.warning("same-time baseline load failed",
                           exc_info=True)
            baseline, baseline_meta = None, {
                "source": "market_snapshots_same_time", "codes": 0,
                "error": "baseline_load_failed"}

    def _sectors():
        industry, concept = sina.fetch_sectors()
        return {**industry, **concept}

    # Fusion inputs in parallel; each fails independently into a
    # missing part instead of failing the whole board. News uses
    # min_score=0 so clarification denials (vetoed to 0) still count.
    with ThreadPoolExecutor(max_workers=4) as ex:
        # Historical replay never pulls current sector tables: with
        # no cutoff-snapshot sectors, sector strength exits scoring.
        f_sectors = None if sectors_bundle or historical \
            else ex.submit(_sectors)
        f_news = ex.submit(news_src.fetch_all_news, 0)
        f_capital = ex.submit(cap.get_capital_maps, stocks_raw)
        f_supplement = None if skip_supplement else ex.submit(
            _fetch_supplement, stocks_raw)
        sectors = sectors_bundle
        sector_source = snapshot_source if sectors_bundle else (
            "unavailable_historical" if historical
            else "collector_snapshot")
        if f_sectors is not None:
            try:
                sectors = f_sectors.result(timeout=30)
                sector_source = "sina_sector_tables"
            except Exception:
                logger.warning("sector fetch failed in picks",
                               exc_info=True)
                sectors, sector_source = {}, "unavailable"
        if f_supplement is None:
            supplement_rows = None
            supplement_status = {
                "ok": True, "needed": _needs_supplement(stocks_raw),
                "skipped": True,
                "reason": "as_of_replay_no_post_cutoff_supplement",
                "source": None, "errors": {}}
        try:
            if f_supplement is not None:
                supplement_rows, supplement_status = \
                    f_supplement.result(timeout=60)
        except Exception as e:
            logger.warning("supplement fetch timed out in picks",
                           exc_info=True)
            supplement_rows = None
            supplement_status = {
                "ok": False, "needed": True,
                "source": "sina_node_paginated",
                "errors": {"supplement": f"{type(e).__name__}: {e}"}}
        supplement_as_of = datetime.now(TZ).isoformat(
            timespec="seconds")
        news_items, news_status = None, {"ok": False, "errors": {}}
        try:
            items, errors = f_news.result(timeout=40)
            news_status = {"ok": bool(items) or len(errors) < 9,
                           "count": len(items), "errors": errors}
            if news_status["ok"]:
                # Stamp first-seen at fetch time (persisted value
                # wins) so scoring cannot use items before the
                # system actually saw them.
                from .. import database as _db
                _now = datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S")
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
            if capital_maps is not None:
                _ok, _reason = capital_available_at(
                    capital_maps, moment, historical=historical)
                inst_status["as_of_ok"] = _ok
                if not _ok:
                    inst_status["ok"] = False
                    inst_status["reason"] = _reason
                    inst_status["note"] = (
                        "机构数据披露晚于研究时点或缺历史版本，"
                        "退出历史评分")
        except Exception as e:
            inst_status["errors"] = {"all": f"{type(e).__name__}: {e}"}
    stocks = enrich_missing_fields(
        stocks_raw, supplement_rows,
        primary_source=snapshot_source,
        supplement_source="sina_node_paginated",
        primary_as_of=report.get("quote_time")
        or report.get("collected_at"),
        supplement_as_of=supplement_as_of,
        snapshot_id=actual_snapshot_id)
    data = build_picks(
        stocks, sectors, news_items=news_items,
        capital_maps=capital_maps,
        source_status={"news": news_status,
                       "institution": inst_status,
                       "volume": {"ok": True, "errors": {},
                                  "baseline_loaded": bool(baseline),
                                  "baseline": baseline_meta,
                                  "note": (None if baseline else
                                           "无历史同时间成交额基线，"
                                           "不加进场分")},
                       "supplement": supplement_status,
                       "sector": {"ok": bool(sectors),
                                  "source": sector_source,
                                  "errors": {}}},
        now=moment, as_of=moment, snapshot_id=actual_snapshot_id,
        baseline=baseline, snapshot_source=snapshot_source,
        historical=historical,
        sectors_verified=bool(sectors_bundle),
        **_gap_inputs(stocks, sectors, moment, historical))
    data["snapshot"] = report
    data["snapshot_source"] = snapshot_source
    data["quote_time"] = report.get("quote_time")
    data["sector_source"] = sector_source
    data["supplement_status"] = supplement_status
    data["requested_snapshot_id"] = snapshot_id
    data["snapshot_id_match"] = (snapshot_id is None
                                 or snapshot_id == actual_snapshot_id)
    if not data["snapshot_id_match"]:
        data["snapshot_id_warning"] = (
            f"请求快照{snapshot_id}与实际使用快照"
            f"{actual_snapshot_id}不一致，以实际快照为准")
    quote_moment = parse_research_as_of(report.get("quote_time"))
    if quote_moment and quote_moment > moment:
        data["snapshot_as_of_warning"] = (
            "行情快照时间晚于research_as_of，回放口径下行情非当时"
            "可见，仅新闻证据按as_of过滤")
    data["updated_at"] = datetime.now(TZ).isoformat(timespec="seconds")
    data["stale"] = False
    return data


def _bundle_snapshot_id(bundle):
    if isinstance(bundle, dict):
        report = bundle.get("snapshot") or bundle.get("report") or {}
        return report.get("snapshot_id")
    report = getattr(bundle, "snapshot", None) or {}
    return report.get("snapshot_id") if isinstance(report, dict) \
        else None


def get_picks(force=False, as_of=None, snapshot_id=None,
              snapshot_provider=None, collector_snapshot=None,
              baseline=None, strict_as_of=False):
    """Cached picks (60s, same snapshot); on fetch failure serve
    stale cache if available. An explicit as_of replay never reads
    or poisons the live cache, and a newer collector snapshot_id
    bypasses a cache built on an older snapshot."""
    requested_id = snapshot_id or _bundle_snapshot_id(
        collector_snapshot)
    with _lock:
        fresh = _cache["data"] and time.time() - _cache["ts"] < CACHE_TTL
        if fresh and not force and as_of is None and baseline is None \
                and not strict_as_of \
                and (requested_id is None
                     or _cache["data"].get("snapshot_id")
                     == requested_id):
            return _cache["data"]
        try:
            data = fetch_picks(
                as_of=as_of, snapshot_id=snapshot_id,
                snapshot_provider=snapshot_provider,
                collector_snapshot=collector_snapshot,
                baseline=baseline, strict_as_of=strict_as_of)
        except Exception:
            logger.warning("picks fetch failed", exc_info=True)
            if _cache["data"] and as_of is None and not strict_as_of:
                return {**_cache["data"], "stale": True}
            raise
        if as_of is None and not strict_as_of:
            _cache.update(ts=time.time(), data=data)
        return data
