"""观澜 A股实时投研工作台 M1 API.

Run: uvicorn app.main:app --host 127.0.0.1 --port 8000  (from backend/)
Serves frontend/dist at / when built.
"""
import asyncio
import json
import os
import queue
import time
from contextlib import asynccontextmanager

from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from . import config, database
from .collector import Collector
from .services import ai_analysis as ai
from .services import backtest as bt
from .services import capital as cap
from .services import financial as fin
from .services import knowledge as kb
from .services import stock_search
from .services import analysis_card as card_svc
from .services import boards as boards_svc
from .services import llm_report
from .services.collector_lock import CollectorLock
from .services import picks_history
from .services import alerts as alert_svc
from .services import ops as ops_svc
from .services import events as event_bus
from .services.market import MarketState

state = MarketState()
collector = Collector(state)
_collector_lock = CollectorLock(config.COLLECTOR_LOCK_PATH)
_readonly_stop = None  # threading.Event for the DB refresher


def _apply_saved_summary(saved):
    if not saved:
        return
    state.indices = saved.get("indices") or state.indices
    state.updated_at = saved.get("updated_at") or state.updated_at
    state.summary_override = {
        k: saved[k] for k in ("stock_count", "valid_count", "up", "down",
                              "flat", "total_amount", "median_pct",
                              "limit_up") if k in saved}


def _readonly_refresher(stop):
    """Read-only worker: reload collector-persisted state from SQLite.

    Full quote/sector snapshots stay in the collector's memory, so
    boards/quotes lists are empty here; overview summary, anomalies
    and news stay current via the DB. Frontend polling is the SSE
    fallback on this worker (its SSE stream only sends hello/heartbeat
    plus periodic market summaries)."""
    import threading  # noqa: F401  (stop is a threading.Event)
    while not stop.wait(5):
        try:
            anomalies = database.recent("anomaly_events", 100)
            news = sorted(database.recent("news_events", 100),
                          key=lambda n: n.get("time", ""), reverse=True)
            saved = database.load_state("market_summary")
            with state.lock:
                state.anomalies = anomalies
                state.news = news
                _apply_saved_summary(saved)
        except Exception:
            pass  # keep last known state; health endpoint shows role


@asynccontextmanager
async def lifespan(_app):
    # Serialise DB init/migrations across workers: two workers racing
    # Alembic on a fresh DB can kill one of them (observed 2026-12-03).
    _init_lock = CollectorLock(config.DB_PATH + ".init.lock")
    try:
        _init_lock.acquire(blocking=True, timeout=60)
        database.init_db(config.DB_PATH)
    finally:
        _init_lock.release()
    state.anomalies = database.recent("anomaly_events", 100)
    state.news = sorted(database.recent("news_events", 100),
                        key=lambda n: n.get("time", ""), reverse=True)
    saved = database.load_state("market_summary")
    if saved:  # restore last snapshot summary across restarts
        _apply_saved_summary(saved)
    global _readonly_stop
    if os.environ.get("GUANLAN_NO_COLLECT", "0") == "1":
        state.collector_role = "disabled"
    else:
        try:
            is_collector = _collector_lock.acquire()
        except Exception:
            is_collector = False  # fail closed: never double-collect
        if is_collector:
            state.collector_role = "collector"
            collector.start()
        else:
            # Another worker collects; this one is read-only.
            import threading
            state.collector_role = "readonly"
            _readonly_stop = threading.Event()
            threading.Thread(target=_readonly_refresher,
                             args=(_readonly_stop,), daemon=True).start()
    yield
    collector.stop()
    if _readonly_stop is not None:
        _readonly_stop.set()
    _collector_lock.release()


app = FastAPI(title="观澜 A股实时投研工作台", version="0.3.0",
              lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173",
                   "http://127.0.0.1:5173"], allow_methods=["*"],
                   allow_headers=["*"])


@app.get("/api/v1/health")
def health():
    return {"ok": True, "collecting": state.collecting,
            "collector_role": state.collector_role,
            "updated_at": state.updated_at}


@app.get("/api/v1/market/overview")
def overview():
    with state.lock:
        return {"updated_at": state.updated_at,
                "collecting": state.collecting,
                "indices": state.indices, **state.summary()}


@app.get("/api/v1/quotes")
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
            raise HTTPException(502, f"stock search failed: {e}")
        return {"total": len(items), "page": 1, "items": items}
    with state.lock:
        rows = list(state.stocks.values())
    key = {"pct": "pct", "amount": "amount", "price": "price"}.get(sort, "pct")
    rows.sort(key=lambda r: r[key], reverse=direction != "asc")
    start = (page - 1) * page_size
    return {"total": len(rows), "page": page,
            "items": rows[start:start + page_size]}


@app.get("/api/v1/stocks/{symbol}")
def stock_detail(symbol: str):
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
                       for s in n.get("stocks") or [])]
    return {"quote": row, "anomalies": anomalies, "news": news}


@app.get("/api/v1/boards")
def boards(kind: str = "industry"):
    with state.lock:
        rows = [s for s in state.sectors.values() if s["kind"] == kind]
    rows.sort(key=lambda s: s["pct"], reverse=True)
    return {"kind": kind, "items": rows}


@app.get("/api/v1/boards/{code}/constituents")
def board_constituents(code: str, force: bool = False):
    with state.lock:
        meta = state.sectors.get(code.lower())
    try:
        return boards_svc.get_constituents(code, board_meta=meta,
                                           force=force)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        # No cache to fall back on: say so, never invent constituents.
        raise HTTPException(502, f"board constituents failed: {e}")


@app.get("/api/v1/ready")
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


@app.get("/api/v1/market/movers")
def movers(limit: int = Query(10, ge=1, le=50)):
    with state.lock:
        rows = [r for r in state.stocks.values() if r.get("price", 0) > 0]
    rows.sort(key=lambda r: r["pct"], reverse=True)
    return {"gainers": rows[:limit], "losers": rows[-limit:][::-1]}


@app.get("/api/v1/anomalies")
def anomalies(limit: int = Query(50, ge=1, le=100)):
    with state.lock:
        return {"items": state.anomalies[:limit]}


@app.get("/api/v1/anomalies/history")
def anomalies_history(date: str = "", kind: str = "", code: str = "",
                      limit: int = Query(200, ge=1, le=1000)):
    return {"items": database.anomaly_history(date, kind, code, limit)}


@app.get("/api/v1/anomalies/days")
def anomalies_days(limit: int = Query(30, ge=1, le=365)):
    return {"items": database.anomaly_days(limit)}


@app.get("/api/v1/anomalies/stats")
def anomalies_stats(date: str = "", kind: str = ""):
    return database.anomaly_stats(date, kind)


@app.get("/api/v1/events")
def events(limit: int = Query(50, ge=1, le=100)):
    with state.lock:
        return {"updated_at": state.news_updated_at,
                "items": state.news[:limit]}


@app.get("/api/v1/system/sources")
def sources():
    return {"items": database.health_rows(),
            "market_updated_at": state.updated_at,
            "news_updated_at": state.news_updated_at,
            "collector_role": state.collector_role,
            "collecting": state.collecting}


# ---- M2: knowledge base, event analysis, research notes ----

@app.get("/api/v1/knowledge")
def knowledge(category: str = "", q: str = ""):
    data = kb.load_kb()
    return {"categories": data["categories"],
            "items": kb.entries(category, q)}


@app.get("/api/v1/knowledge/{entry_id}")
def knowledge_detail(entry_id: str):
    entry = kb.get_entry(entry_id)
    if not entry:
        raise HTTPException(404, "knowledge entry not found")
    return entry


@app.get("/api/v1/events/analysis")
def events_analysis(limit: int = Query(50, ge=1, le=100)):
    with state.lock:
        news = list(state.news[:limit])
        anomalies = list(state.anomalies[:limit])
    out_news = []
    for n in news:
        tags, related = kb.tag_event(n.get("text", ""))
        out_news.append({**n, "tags": tags, "related_knowledge": related})
    out_anom = []
    for a in anomalies:
        tags, related = kb.tag_event(a.get("name", ""), a.get("kind", ""))
        out_anom.append({**a, "tags": tags, "related_knowledge": related})
    return {"news": out_news, "anomalies": out_anom}


@app.get("/api/v1/notes")
def notes(symbol: str = ""):
    return {"items": database.list_notes(symbol=symbol.lower())}


@app.post("/api/v1/notes")
def create_note(payload: dict = Body(...)):
    title = str(payload.get("title") or "").strip()
    body = str(payload.get("body") or "").strip()
    if not title and not body:
        raise HTTPException(400, "title or body required")
    note_id = database.add_note(
        int(time.time()), title, body, payload.get("tags") or [],
        symbol=str(payload.get("symbol") or "").lower())
    return {"id": note_id}


@app.patch("/api/v1/notes/{note_id}")
def patch_note(note_id: int, payload: dict = Body(...)):
    ok = database.update_note(
        note_id,
        title=payload.get("title"), body=payload.get("body"),
        tags=payload.get("tags"),
        symbol=(str(payload["symbol"]).lower()
                if "symbol" in payload else None))
    if not ok:
        raise HTTPException(404, "note not found")
    return {"ok": True}


@app.delete("/api/v1/notes/{note_id}")
def remove_note(note_id: int):
    if not database.delete_note(note_id):
        raise HTTPException(404, "note not found")
    return {"ok": True}


# ---- AI自动分析: knowledge-grounded short/long potential picks ----

@app.get("/api/v1/analysis/picks")
def analysis_picks(force: bool = False):
    try:
        return ai.get_picks(force=force)
    except Exception as e:
        raise HTTPException(502, f"analysis data failed: {e}")


@app.post("/api/v1/analysis/picks/save")
def picks_save():
    try:
        return picks_history.save_all(ai.get_picks())
    except Exception as e:
        raise HTTPException(502, f"analysis data failed: {e}")


@app.get("/api/v1/analysis/picks/dates")
def picks_dates():
    return {"items": database.picks_dates()}


@app.get("/api/v1/analysis/picks/history")
def picks_history_items(date: str = "", board: str = "short"):
    if board not in picks_history.BOARDS:
        raise HTTPException(400, "unknown board")
    date = date or (database.picks_dates(limit=1) or [""])[0]
    items = database.get_picks_snapshot(date, board) if date else None
    if items is None:
        raise HTTPException(404, "no snapshot for date/board")
    return {"date": date, "board": board, "items": items}


@app.get("/api/v1/analysis/picks/compare")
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


@app.post("/api/v1/analysis/picks/daily")
def picks_daily():
    try:
        picks_history.save_all(ai.get_picks())
    except Exception as e:
        raise HTTPException(502, f"analysis data failed: {e}")
    return picks_history.bulletin()


@app.get("/api/v1/analysis/picks/bulletin")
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
                       for s in n.get("stocks") or [])]
        stocks = list(state.stocks.values())
    financial = None
    try:
        financial = fin.get_financial_check(code, quote=row)
    except Exception:
        financial = None  # degrade honestly, card labels 无数据
    capital = None
    # Only use institution maps when already cached fresh; never make
    # the card wait on a cold capital fetch.
    if cap._maps_cache["data"] and \
            time.time() - cap._maps_cache["ts"] < cap.CACHE_TTL:
        maps = cap._maps_cache["data"]
        inst = (maps.get("institution") or {}).get(code)
        if inst is not None:
            capital = {"institution_net_yi": inst.get("net_yi"),
                       "trade_date": maps.get("trade_date")}
    return card_svc.build_card(row, financial, news, anomalies, capital)


@app.get("/api/v1/stocks/{symbol}/analysis-card")
def analysis_card(symbol: str):
    return _build_card(symbol)


@app.get("/api/v1/stocks/{symbol}/research-report")
def research_report(symbol: str):
    # Rule engine by default; LLM only when explicitly configured
    # (see services/llm_report.py and README outbound-scope note).
    return llm_report.build_report(_build_card(symbol))


# ---- 机构与主力信号: 龙虎榜机构席位/大宗折价/北向/量价推断 ----

@app.get("/api/v1/capital/signals")
def capital_signals(force: bool = False):
    with state.lock:
        stocks = list(state.stocks.values())
    try:
        return cap.get_signals(stocks, force=force)
    except Exception as e:
        raise HTTPException(502, f"capital data failed: {e}")


# ---- 单股财报核查: 三大报表规则核查 + 知识库fundamental引用 ----

@app.get("/api/v1/stock/{code}/financial-check")
def financial_check(code: str, force: bool = False):
    code6 = "".join(ch for ch in code if ch.isdigit())[-6:]
    if len(code6) != 6:
        raise HTTPException(400, "invalid stock code")
    with state.lock:
        quote = state.stocks.get(code6)
    if not quote:  # off-hours: resolve via full-market search for PE/PB
        try:
            quote = stock_search.resolve_stock(state, code6)
        except Exception:
            quote = None
    try:
        return fin.get_financial_check(code6, quote=quote, force=force)
    except Exception as e:
        raise HTTPException(502, f"financial data failed: {e}")


# ---- M3: strategy lab backtest (research only, no auto trading) ----

@app.get("/api/v1/backtest/strategies")
def backtest_strategies():
    return {"items": [{"id": k, "label": v}
                      for k, v in bt.STRATEGIES.items()]}


@app.get("/api/v1/backtest")
def backtest(symbol: str, strategy: str = "ma_breakout",
             count: int = Query(320, ge=120, le=800)):
    if strategy not in bt.STRATEGIES:
        raise HTTPException(400, "unknown strategy")
    try:
        sym, bars, source = bt.fetch_daily(symbol, count)
        result = bt.run_backtest(bars, strategy, symbol=sym)
    except Exception as e:
        raise HTTPException(502, f"backtest data failed: {e}")
    return {"symbol": sym, "source": source, **result}



# ---- SSE realtime push (supplements polling; auto-reconnect client) ----

@app.get("/api/v1/stream")
async def stream(request: Request):
    q = event_bus.subscribe()

    async def gen():
        try:
            with state.lock:
                hello = {"updated_at": state.updated_at,
                          "collecting": state.collecting,
                          "indices": state.indices, **state.summary()}
            yield f"event: market\ndata: {json.dumps(hello, ensure_ascii=False)}\n\n"
            idle = 0
            ticks = 0
            while not await request.is_disconnected():
                ticks += 1
                if state.collector_role == "readonly" and ticks % 15 == 0:
                    with state.lock:
                        payload = {"updated_at": state.updated_at,
                                   "collecting": state.collecting,
                                   "indices": state.indices,
                                   **state.summary()}
                    yield (f"event: market\ndata: "
                           f"{json.dumps(payload, ensure_ascii=False)}\n\n")
                try:
                    kind, payload = q.get_nowait()
                    idle = 0
                    yield (f"event: {kind}\ndata: "
                           f"{json.dumps(payload, ensure_ascii=False)}\n\n")
                except queue.Empty:
                    idle += 1
                    if idle >= 15:  # heartbeat ~15s
                        idle = 0
                        yield ": heartbeat\n\n"
                    await asyncio.sleep(1)
        finally:
            event_bus.unsubscribe(q)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache",
                                      "X-Accel-Buffering": "no"})


# ---- settings (persisted; downside anomaly switch default off) ----

@app.get("/api/v1/settings")
def get_settings():
    return {"downside_anomaly": bool(
        database.get_setting("downside_anomaly", False))}


@app.put("/api/v1/settings")
def put_settings(payload: dict = Body(...)):
    if "downside_anomaly" in payload:
        database.set_setting("downside_anomaly",
                             bool(payload["downside_anomaly"]))
    return get_settings()


# ---- watchlist (persisted) ----

@app.get("/api/v1/watchlist")
def watchlist():
    items = database.list_watchlist()
    with state.lock:
        for it in items:
            q = state.stocks.get(it["code"])
            it["quote"] = q
    return {"items": items}


@app.post("/api/v1/watchlist")
def add_watch(payload: dict = Body(...)):
    symbol = str(payload.get("symbol") or "").strip().lower()
    code = "".join(c for c in symbol if c.isdigit())[-6:]
    if len(code) != 6:
        raise HTTPException(400, "invalid symbol")
    if len(symbol) != 8:
        symbol = ("sh" if code[0] in "69" else
                  "bj" if code.startswith(("920", "4", "8")) else "sz") + code
    database.add_watch(symbol, code, str(payload.get("name") or ""))
    return {"ok": True, "symbol": symbol}


@app.delete("/api/v1/watchlist/{symbol}")
def remove_watch(symbol: str):
    if not database.remove_watch(symbol.lower()):
        raise HTTPException(404, "not in watchlist")
    return {"ok": True}


# ---- 价格预警 (turn32 merge; remind only, never place orders) ----

@app.get("/api/v1/alerts")
def list_alerts(include_triggered: bool = True, symbol: str = ""):
    with state.lock:
        stocks = dict(state.stocks)
    alert_svc.evaluate(stocks)  # 查询时评估触发状态
    try:
        items = alert_svc.listing(stocks, include_triggered, symbol)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"items": items, "directions": list(alert_svc.DIRECTIONS),
            "disclaimer": alert_svc.DISCLAIMER}


@app.post("/api/v1/alerts", status_code=201)
def create_alert(payload: dict = Body(...)):
    with state.lock:
        stocks = dict(state.stocks)
    try:
        return alert_svc.create(
            payload.get("symbol"), payload.get("direction"),
            payload.get("price"), name=str(payload.get("name") or ""),
            note=str(payload.get("note") or ""), stocks=stocks)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/v1/alerts/{alert_id}")
def delete_alert(alert_id: int):
    if not alert_svc.remove(alert_id):
        raise HTTPException(404, "alert not found")
    return {"ok": True, "removed": alert_id}


@app.post("/api/v1/alerts/evaluate")
def evaluate_alerts():
    with state.lock:
        stocks = dict(state.stocks)
    triggered = alert_svc.evaluate(stocks)
    return {"triggered": triggered, "count": len(triggered),
            "disclaimer": alert_svc.DISCLAIMER}


# ---- 系统自检 + 自选推送摘要 (turn32 merge) ----

@app.get("/api/v1/system/selftest")
def system_selftest():
    return ops_svc.selftest(state)


@app.get("/api/v1/push/digest")
def push_digest(minutes: int = Query(30, ge=5, le=240),
                limit: int = Query(10, ge=1, le=50)):
    return ops_svc.push_digest(state, minutes=minutes, limit=limit)


# ---- online backup / restore ----

@app.get("/api/v1/system/backup")
def backup():
    data = database.export_backup_bytes()
    stamp = time.strftime("%Y%m%d-%H%M%S")
    return Response(data, media_type="application/octet-stream", headers={
        "Content-Disposition":
            f'attachment; filename="guanlan-backup-{stamp}.db"'})


@app.post("/api/v1/system/restore")
async def restore(request: Request):
    data = await request.body()
    if not data:
        raise HTTPException(400, "empty upload")
    try:
        database.restore_backup_bytes(data)
    except ValueError as e:
        raise HTTPException(400, f"invalid backup: {e}")
    with state.lock:
        state.anomalies = database.recent("anomaly_events", 100)
        state.news = sorted(database.recent("news_events", 100),
                            key=lambda n: n.get("time", ""), reverse=True)
    return {"ok": True, "settings": get_settings()}


# ---- chart data: minute breadth history + daily K ----

@app.get("/api/v1/market/history")
def market_history(limit: int = Query(240, ge=1, le=1000)):
    return {"items": database.minute_history(limit)}


@app.get("/api/v1/stock/{code}/kline")
def stock_kline(code: str, count: int = Query(120, ge=30, le=800)):
    try:
        sym, bars, source = bt.fetch_daily(code, count)
    except Exception as e:
        raise HTTPException(502, f"kline data failed: {e}")
    return {"symbol": sym, "source": source, "bars": bars}


_dist = os.path.join(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))), "frontend", "dist")
if os.path.isdir(_dist):
    app.mount("/", StaticFiles(directory=_dist, html=True), name="frontend")
