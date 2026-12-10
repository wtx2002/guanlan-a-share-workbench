"""Competitor-gap routes: limit review / reason cards / screener /
event calendar / valuation coordinate. Display only; push rules
（只推自选） unchanged."""
import threading
import time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Body, HTTPException, Query

from .. import database
from ..services import (
    anomaly_reasons,
    boards,
    datacenter,
    event_calendar,
    limit_review,
    screener,
    valuation,
)
from ..state import state

router = APIRouter()
TZ = ZoneInfo("Asia/Shanghai")


def _stocks():
    with state.lock:
        return dict(state.stocks)


def _sectors():
    with state.lock:
        return dict(state.sectors)


@router.get("/api/v1/market/limit-review")
def get_limit_review():
    stocks = _stocks()
    with state.lock:
        snapshot_at = state.quote_time or state.updated_at
    result = limit_review.get_review(
        stocks, today=datetime.now(TZ).date(),
        snapshot_at=snapshot_at)
    result["snapshot_stock_count"] = len(stocks)
    if len(stocks) < 1000:
        result["snapshot_note"] = (
            f"行情快照只有{len(stocks)}只股票（不足1000只），"
            "结果不完整，表现可能不全")
        result["complete"] = False
    return result


@router.get("/api/v1/anomalies/reason-cards")
def get_reason_cards(date_str: str = Query("", alias="date"),
                     code: str = "", limit: int = Query(50, ge=1, le=200)):
    today = datetime.now(TZ).date()
    if date_str:
        try:
            day_date = date.fromisoformat(date_str)
        except ValueError:
            raise HTTPException(
                422, "日期格式不对，应为 YYYY-MM-DD") from None
        if day_date.isoformat() != date_str:
            raise HTTPException(422, "日期格式不对，应为 YYYY-MM-DD")
    else:
        day_date = today
    day = day_date.isoformat()
    is_today = day_date == today
    anomalies = database.anomaly_history(date=day, code=code, limit=1000)
    if not anomalies and is_today:
        # 实时内存只属于今天；历史无记录就明示空缺，不拿今天的
        # 异动冒充历史日。
        with state.lock:
            live = list(state.anomalies)
        anomalies = [a for a in database.filter_day_anomalies(
            live, day=day_date)
            if not code or a.get("code") == code]
    day_start = datetime(day_date.year, day_date.month, day_date.day,
                         tzinfo=TZ)
    # 证据窗为异动前48小时至后2小时；先限首次可见窗口再截取。
    since = int((day_start - timedelta(hours=48)).timestamp())
    until = int((day_start + timedelta(days=1, hours=2)).timestamp())
    news = database.news_since(since, until=until)
    if not news and is_today:
        with state.lock:
            news = list(state.news)
    if anomalies and is_today:
        board_map, meta = datacenter.board_mapping()
    elif anomalies:
        # 没有历史板块映射存档，不拿当前映射和当前板块行情
        # 给历史日归因。
        board_map, meta = {}, {
            "ok": False, "skipped": True,
            "error": "历史日无板块映射存档，未使用当前映射",
            "source": "东方财富预约披露表 BOARD_NAME"}
    else:
        # No cards to attribute: fetching the full board mapping
        # (cold ~13s, 6k rows) would be pure waste. Label the skip
        # instead of pretending the mapping was checked.
        board_map, meta = {}, {
            "ok": False, "skipped": True,
            "error": "无异动记录，未取板块映射",
            "source": "东方财富预约披露表 BOARD_NAME"}
    result = anomaly_reasons.build_cards(
        anomalies[:1000], news,
        sectors=_sectors() if is_today else {},
        board_map=board_map if meta.get("ok") else {})
    result["cards"] = result["cards"][:limit]
    result["date"] = day
    result["board_mapping"] = meta
    return result


@router.post("/api/v1/screener/parse")
def parse_screener(payload: dict = Body(...)):
    return screener.parse_query(payload.get("text") or "")


_universe_cache = {"ts": 0.0, "stocks": None}
_universe_lock = threading.Lock()
UNIVERSE_CACHE_TTL = 60


def _universe():
    stocks = list(_stocks().values())
    source = "全市场行情快照"
    if len(stocks) < 1000:
        # Off-hours fallback re-pulled the full paginated listing
        # (~4.5s) on every screener run; cache it 60s (same TTL as
        # picks) and label the cache in the source string.
        with _universe_lock:
            fresh = _universe_cache["stocks"] and \
                time.time() - _universe_cache["ts"] < UNIVERSE_CACHE_TTL
            if fresh:
                return (list(_universe_cache["stocks"]),
                        "新浪分页名单（快照不足时回退，60秒缓存）")
        from ..sources import sina
        stocks = sina.fetch_symbol_list()
        with _universe_lock:
            _universe_cache.update(ts=time.time(), stocks=list(stocks))
        source = "新浪分页名单（快照不足时回退）"
    elif any(s.get("per") is None and s.get("mktcap") is None
             for s in stocks[:50]):
        try:
            from ..services import ai_analysis as ai
            supplement, status = ai._fetch_supplement(stocks)
            if supplement:
                stocks = ai.enrich_missing_fields(
                    stocks, supplement,
                    supplement_source="sina_node_paginated")
                source += "+估值字段补充"
        except Exception:  # noqa: BLE001 - labelled in result basis
            source += "（估值补充失败，缺字段股票将排除并计数）"
    return stocks, source


@router.post("/api/v1/screener/run")
def run_screener(payload: dict = Body(...)):
    parsed = screener.parse_query(payload.get("text") or "") \
        if payload.get("text") else {"conditions": [], "unparsed": []}
    conditions = payload.get("conditions") or parsed["conditions"]
    if not conditions:
        raise HTTPException(400, "no conditions: 无法解析或未提供条件")
    try:
        stocks, source = _universe()
    except Exception as e:
        raise HTTPException(502, f"quote universe failed: {e}") from e
    sector_codes, sector_note = None, None
    sector_cond = next((c for c in conditions
                        if c.get("field") == "sector"), None)
    if sector_cond:
        name = str(sector_cond.get("value") or "")
        board_map, meta = datacenter.board_mapping()
        codes = {c for c, b in board_map.items()
                 if (b or {}).get("board_name") == name}
        if codes:
            sector_codes = codes
            sector_note = f"行业板块「{name}」成员{len(codes)}只（东财映射）"
        else:
            match = next((code for code, row in _sectors().items()
                          if row.get("name") == name), None)
            if match:
                try:
                    result = boards.get_constituents(match)
                    sector_codes = {str(r.get("code"))
                                    for r in result.get("items") or []}
                    sector_note = (f"板块「{name}」成分股"
                                   f"{len(sector_codes)}只（新浪）")
                except Exception as e:  # noqa: BLE001
                    sector_note = f"板块「{name}」成分股取不到：{e}"
            else:
                sector_note = f"未找到板块「{name}」，该条件未生效（降级）"
    financial, fin_meta, pool_note = {}, None, None
    needs_financial = any(
        screener.FIELDS.get(c.get("field"), ("", "", ""))[2] == "financial"
        for c in conditions)
    universe = stocks
    if needs_financial:
        quote_conds = [c for c in conditions
                       if screener.FIELDS.get(c.get("field"),
                                              ("", "", ""))[2]
                       != "financial"]
        pre = screener.run_screen(stocks, quote_conds,
                                  sector_codes=sector_codes,
                                  sector_note=sector_note, limit=500)
        candidate_codes = [r["code"] for r in pre["results"][:300]]
        if pre["matched_count"] > 300:
            pool_note = (f"行情条件命中{pre['matched_count']}只，财务核查"
                         "截断为成交额前300只（明示，非全市场财务筛选）")
        by_code = {str(s.get("code")): s for s in stocks}
        universe = [by_code[c] for c in candidate_codes if c in by_code]
        if candidate_codes:
            financial, fin_meta = datacenter.financial_summaries(
                candidate_codes)
    result = screener.run_screen(
        universe, conditions, financial=financial,
        sector_codes=sector_codes, sector_note=sector_note,
        limit=int(payload.get("limit") or 100))
    result.update(conditions=conditions, unparsed=parsed["unparsed"],
                  universe_source=source, financial_meta=fin_meta,
                  candidate_pool_note=pool_note,
                  sector_note=sector_note)
    if needs_financial:
        result["universe_count"] = len(stocks)
        result["candidate_pool_count"] = len(universe)
    return result


@router.get("/api/v1/events/calendar")
def get_event_calendar(days: int = Query(30, ge=1, le=180),
                       scope: str = "watchlist", code: str = ""):
    if code:
        codes = [code]
    elif scope == "market":
        codes = None
    else:
        codes = [w["code"] for w in database.list_watchlist()]
        if not codes:
            return {"days": days, "scope": "watchlist", "codes": [],
                    "events": [], "categories": {},
                    "basis": "自选为空，无事件；可切全市场重点查看",
                    "from": date.today().isoformat(),
                    "to": (date.today()
                           + timedelta(days=days)).isoformat()}
    return event_calendar.fetch_calendar(days=days, codes=codes)


@router.get("/api/v1/valuation/coordinate")
def get_valuation_coordinate(symbol: str):
    from ..services.backtest import normalize_symbol
    sym = normalize_symbol(symbol)
    return valuation.get_valuation(sym[-6:], sym, _stocks())
