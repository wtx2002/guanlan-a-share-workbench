"""AI picks, analysis card and research-report routes.

Board, card and report share one research moment + quote snapshot:
picks consume the collector's validated snapshot bundle captured
atomically here (ai_analysis never imports state), and all three
routes accept ?as_of= so evidence counts only from
max(published_at, first_seen_at) <= as_of under the same
snapshot_id."""
import time
from datetime import datetime
from zoneinfo import ZoneInfo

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


def _collector_bundle():
    """Atomic copy of the collector's validated snapshot, or None
    when the collector holds no usable snapshot yet."""
    with state.lock:
        report = state.snapshot
        if not state.stocks or not report or not report.get("ok") \
                or not report.get("snapshot_id"):
            return None
        return {"stocks": [dict(r) for r in state.stocks.values()],
                "sectors": {k: dict(v)
                            for k, v in state.sectors.items()},
                "snapshot": dict(report)}


# Other get_picks callers (save/daily, jobs) share the collector
# snapshot too, without ai_analysis importing state (no cycle).
ai.set_snapshot_provider(_collector_bundle)


def _parse_as_of(as_of):
    if as_of is None or as_of == "":
        return None
    moment = ai.parse_research_as_of(as_of)
    if moment is None:
        raise HTTPException(400, f"invalid as_of: {as_of!r}")
    return moment


def _get_picks(force=False, as_of=None):
    moment = _parse_as_of(as_of)
    bundle = _collector_bundle()
    if bundle is None and moment is None:
        return ai.get_picks(force=force)
    return ai.get_picks(
        force=force, as_of=moment,
        snapshot_id=(bundle or {}).get("snapshot", {})
        .get("snapshot_id"),
        collector_snapshot=bundle)


@router.get("/api/v1/analysis/picks")
def analysis_picks(force: bool = False,
                   as_of: str = Query(default=None)):
    try:
        return _get_picks(force=force, as_of=as_of)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(502, f"analysis data failed: {e}")


@router.post("/api/v1/analysis/picks/save")
def picks_save():
    try:
        return picks_history.save_all(_get_picks())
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
        picks_history.save_all(_get_picks())
    except Exception as e:
        raise HTTPException(502, f"analysis data failed: {e}")
    return picks_history.bulletin()


@router.get("/api/v1/analysis/picks/bulletin")
def picks_bulletin(date: str = ""):
    result = picks_history.bulletin(date or None)
    if result is None:
        raise HTTPException(404, "no picks snapshot yet")
    return result


def _build_card(symbol, as_of=None):
    moment = _parse_as_of(as_of)
    try:
        row = stock_search.resolve_stock(state, symbol)
    except Exception as e:
        raise HTTPException(502, f"stock search failed: {e}")
    if not row:
        raise HTTPException(404, "stock not found in full-market listing")
    code = row["code"]
    with state.lock:
        # Quote row + snapshot_id from the same collector snapshot,
        # so the card cites the snapshot the board ranked on.
        snapshot_id = (state.snapshot or {}).get("snapshot_id")
        if code in state.stocks:
            row = dict(state.stocks[code])
        anomalies = [a for a in state.anomalies if a.get("code") == code
                     and (moment is None
                          or not a.get("ts")
                          or a["ts"] <= moment.timestamp())]
        news = [n for n in state.news
                if any(s.get("symbol", "").endswith(code)
                       for s in n.get("stocks") or [])
                or (row.get("name") and len(row["name"]) >= 3
                    and row["name"] in (n.get("text") or ""))]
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
    # News evidence is as-of filtered inside build_card by
    # max(published, first_seen); same snapshot_id as the board.
    card = card_svc.build_card(
        row, financial, news, anomalies, capital, as_of=moment,
        capital_state=capital_state, financial_state=financial_state,
        snapshot_id=snapshot_id)
    research_as_of = (moment or datetime.now(
        ZoneInfo("Asia/Shanghai"))).isoformat(timespec="seconds")
    card["research_as_of"] = research_as_of
    card["snapshot_id"] = snapshot_id
    if moment is not None:
        card["as_of_note"] = ("新闻/异动按as_of过滤（可用时间="
                              "max(发布时间,首次见到)）；财报/机构为"
                              "当前披露口径，非as_of当时快照")
    return card


@router.get("/api/v1/stocks/{symbol}/analysis-card")
def analysis_card(symbol: str, as_of: str = Query(default=None)):
    return _build_card(symbol, as_of=as_of)


@router.get("/api/v1/stocks/{symbol}/research-report")
def research_report(symbol: str, as_of: str = Query(default=None)):
    # Rule engine by default; LLM only when explicitly configured
    # (see services/llm_report.py and README outbound-scope note).
    card = _build_card(symbol, as_of=as_of)
    report = llm_report.build_report(card)
    report["research_as_of"] = card["research_as_of"]
    report["as_of"] = card.get("as_of")
    report["snapshot_id"] = card["snapshot_id"]
    return report
