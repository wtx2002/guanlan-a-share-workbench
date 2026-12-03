"""AI picks, analysis card and research-report routes."""
import time

from fastapi import APIRouter, HTTPException, Query

from .. import database
from ..services import ai_analysis as ai
from ..services import analysis_card as card_svc
from ..services import capital as cap
from ..services import financial as fin
from ..services import llm_report
from ..services import picks_history
from ..services import stock_search
from ..state import state

router = APIRouter()


@router.get("/api/v1/analysis/picks")
def analysis_picks(force: bool = False):
    try:
        return ai.get_picks(force=force)
    except Exception as e:
        raise HTTPException(502, f"analysis data failed: {e}")


@router.post("/api/v1/analysis/picks/save")
def picks_save():
    try:
        return picks_history.save_all(ai.get_picks())
    except Exception as e:
        raise HTTPException(502, f"analysis data failed: {e}")


@router.get("/api/v1/analysis/picks/dates")
def picks_dates():
    return {"items": database.picks_dates()}


@router.get("/api/v1/analysis/picks/history")
def picks_history_items(date: str = "", board: str = "short"):
    if board not in picks_history.BOARDS:
        raise HTTPException(400, "unknown board")
    date = date or (database.picks_dates(limit=1) or [""])[0]
    items = database.get_picks_snapshot(date, board) if date else None
    if items is None:
        raise HTTPException(404, "no snapshot for date/board")
    return {"date": date, "board": board, "items": items}


@router.get("/api/v1/analysis/picks/compare")
def picks_compare(board: str = "short", date_from: str = "",
                  date_to: str = ""):
    if board not in picks_history.BOARDS:
        raise HTTPException(400, "unknown board")
    dates = database.picks_dates(limit=2)
    date_to = date_to or (dates[0] if dates else "")
    date_from = date_from or (dates[1] if len(dates) > 1 else "")
    result = picks_history.compare(board, date_from, date_to)
    if result is None:
        raise HTTPException(404, "snapshot not found for compare dates")
    return result


@router.post("/api/v1/analysis/picks/daily")
def picks_daily():
    try:
        picks_history.save_all(ai.get_picks())
    except Exception as e:
        raise HTTPException(502, f"analysis data failed: {e}")
    return picks_history.bulletin()


@router.get("/api/v1/analysis/picks/bulletin")
def picks_bulletin(date: str = ""):
    result = picks_history.bulletin(date or None)
    if result is None:
        raise HTTPException(404, "no picks snapshot yet")
    return result


def _build_card(symbol):
    try:
        row = stock_search.resolve_stock(state, symbol)
    except Exception as e:
        raise HTTPException(502, f"stock search failed: {e}")
    if not row:
        raise HTTPException(404, "stock not found in full-market listing")
    code = row["code"]
    with state.lock:
        anomalies = [a for a in state.anomalies if a.get("code") == code]
        news = [n for n in state.news
                if any(s.get("symbol", "").endswith(code)
                       for s in n.get("stocks") or [])
                or (row.get("name") and len(row["name"]) >= 3
                    and row["name"] in (n.get("text") or ""))]
        stocks = list(state.stocks.values())
    financial, financial_state = None, "missing"
    try:
        financial = fin.get_financial_check(code, quote=row)
        financial_state = "ok" if financial else "no_match"
    except Exception:
        financial_state = "source_down"
    capital, capital_state = None, "cold_cache"
    # Only use institution maps when already cached fresh; never make
    # the card wait on a cold capital fetch.
    if cap._maps_cache["data"] and \
            time.time() - cap._maps_cache["ts"] < cap.CACHE_TTL:
        maps = cap._maps_cache["data"]
        inst = (maps.get("institution") or {}).get(code)
        if inst is not None:
            capital = {"institution_net_yi": inst.get("net_yi"),
                       "trade_date": maps.get("trade_date")}
            capital_state = "ok"
        elif (maps.get("errors") or {}).get("billboard"):
            capital_state = "source_down"
        else:
            capital_state = "no_match"
    return card_svc.build_card(
        row, financial, news, anomalies, capital,
        capital_state=capital_state, financial_state=financial_state,
        snapshot_id=(state.snapshot or {}).get("snapshot_id"))


@router.get("/api/v1/stocks/{symbol}/analysis-card")
def analysis_card(symbol: str):
    return _build_card(symbol)


@router.get("/api/v1/stocks/{symbol}/research-report")
def research_report(symbol: str):
    # Rule engine by default; LLM only when explicitly configured
    # (see services/llm_report.py and README outbound-scope note).
    return llm_report.build_report(_build_card(symbol))
