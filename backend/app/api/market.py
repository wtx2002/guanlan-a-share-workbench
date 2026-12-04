"""Market, boards, anomalies, events, source-health routes."""
from fastapi import APIRouter, HTTPException, Query

from .. import database
from ..services import boards as boards_svc
from ..services import stock_search
from ..state import state

router = APIRouter()


@router.get("/api/v1/health")
def health():
    return {"ok": True, "collecting": state.collecting,
            "collector_role": state.collector_role,
            "updated_at": state.updated_at}


@router.get("/api/v1/market/overview")
def overview():
    with state.lock:
        return {"updated_at": state.updated_at,
                "collecting": state.collecting,
                "quote_time": state.quote_time,
                "collected_at": state.collected_at,
                "trading_phase": state.trading_phase,
                "sector_status": state.sector_status,
                "snapshot": state.snapshot,
                "last_rejected": state.last_rejected,
                "indices": state.indices, **state.summary()}


@router.get("/api/v1/quotes")
def quotes(sort: str = "pct", direction: str = "desc",
           page: int = Query(1, ge=1),
           page_size: int = Query(50, ge=1, le=200),
           q: str = ""):
    if q.strip():
        # Full-market fuzzy search by name/code. Must not depend on the
        # in-memory snapshot alone: it is empty outside trading hours.
        try:
            items = stock_search.search_stocks(state, q, limit=page_size)
        except Exception as e:
            raise HTTPException(502, f"stock search failed: {e}") from e
        return {"total": len(items), "page": 1, "items": items}
    with state.lock:
        rows = list(state.stocks.values())
    key = {"pct": "pct", "amount": "amount", "price": "price"}.get(sort, "pct")
    rows.sort(key=lambda r: r[key], reverse=direction != "asc")
    start = (page - 1) * page_size
    return {"total": len(rows), "page": page,
            "items": rows[start:start + page_size]}


@router.get("/api/v1/stocks/{symbol}")
def stock_detail(symbol: str):
    try:
        row = stock_search.resolve_stock(state, symbol)
    except Exception as e:
        raise HTTPException(502, f"stock search failed: {e}") from e
    if not row:
        raise HTTPException(404, "stock not found in full-market listing")
    code = row["code"]
    with state.lock:
        anomalies = [a for a in state.anomalies if a.get("code") == code]
        from ..services.symbols import linked_stock_codes
        news = [n for n in state.news
                if code in linked_stock_codes(n)]
    return {"quote": row, "anomalies": anomalies, "news": news}


@router.get("/api/v1/boards")
def boards(kind: str = "industry"):
    with state.lock:
        rows = [s for s in state.sectors.values() if s["kind"] == kind]
    rows.sort(key=lambda s: s["pct"], reverse=True)
    return {"kind": kind, "items": rows}


@router.get("/api/v1/boards/{code}/constituents")
def board_constituents(code: str, force: bool = False):
    with state.lock:
        meta = state.sectors.get(code.lower())
    try:
        return boards_svc.get_constituents(code, board_meta=meta,
                                           force=force)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except Exception as e:
        # No cache to fall back on: say so, never invent constituents.
        raise HTTPException(502, f"board constituents failed: {e}") from e


@router.get("/api/v1/ready")
def ready():
    try:
        days = database.anomaly_days(limit=1)
        db_ok = True
    except Exception:
        days, db_ok = [], False
    return {"ok": db_ok, "collecting": state.collecting,
            "collector_role": state.collector_role,
            "updated_at": state.updated_at,
            "stock_count": len(state.stocks),
            "anomaly_days": days}


@router.get("/api/v1/market/movers")
def movers(limit: int = Query(10, ge=1, le=50)):
    with state.lock:
        rows = [r for r in state.stocks.values() if r.get("price", 0) > 0]
    rows.sort(key=lambda r: r["pct"], reverse=True)
    return {"gainers": rows[:limit], "losers": rows[-limit:][::-1]}


@router.get("/api/v1/anomalies")
def anomalies(limit: int = Query(50, ge=1, le=100)):
    with state.lock:
        items = database.filter_day_anomalies(state.anomalies)
    return {"items": items[:limit]}


@router.get("/api/v1/anomalies/history")
def anomalies_history(date: str = "", kind: str = "", code: str = "",
                      limit: int = Query(200, ge=1, le=1000)):
    return {"items": database.anomaly_history(date, kind, code, limit)}


@router.get("/api/v1/anomalies/days")
def anomalies_days(limit: int = Query(30, ge=1, le=365)):
    return {"items": database.anomaly_days(limit)}


@router.get("/api/v1/anomalies/stats")
def anomalies_stats(date: str = "", kind: str = ""):
    return database.anomaly_stats(date, kind)


@router.get("/api/v1/events")
def events(limit: int = Query(50, ge=1, le=100)):
    with state.lock:
        return {"updated_at": state.news_updated_at,
                "items": state.news[:limit]}


@router.get("/api/v1/system/sources")
def sources():
    from .. import resilience
    return {"items": database.health_rows(),
            "breakers": resilience.all_breaker_snapshots(),
            "market_updated_at": state.updated_at,
            "news_updated_at": state.news_updated_at,
            "collector_role": state.collector_role,
            "collecting": state.collecting}
