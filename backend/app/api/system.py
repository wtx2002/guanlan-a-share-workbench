"""SSE stream, settings, watchlist, alerts, ops, backup, charts."""
import asyncio
import json
import queue
import time

from fastapi import APIRouter, Body, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse

from .. import database
from ..services import acceptance as acceptance_svc
from ..services import alerts as alert_svc
from ..services import backtest as bt
from ..services import briefing as briefing_svc
from ..services import events as event_bus
from ..services import ops as ops_svc
from ..state import state

router = APIRouter()


@router.get("/api/v1/stream")
async def stream(request: Request):
    q = event_bus.subscribe()

    async def gen():
        try:
            with state.lock:
                hello = {"updated_at": state.updated_at,
                          "collecting": state.collecting,
                          "indices": state.indices, **state.summary()}
            yield f"event: market\ndata: {json.dumps(hello, ensure_ascii=False)}\n\n"
            # Poll at 50ms, not 1s: the old sleep(1) added up to a
            # full second (avg ~0.5s) of pure push latency to every
            # market/anomaly event at the open. Heartbeat and the
            # readonly refresh stay ~15s, now on wall-clock deadlines
            # so event bursts cannot stretch or compress them.
            next_heartbeat = time.monotonic() + 15
            next_readonly = time.monotonic() + 15
            while not await request.is_disconnected():
                now = time.monotonic()
                if state.collector_role == "readonly" \
                        and now >= next_readonly:
                    next_readonly = now + 15
                    with state.lock:
                        payload = {"updated_at": state.updated_at,
                                   "collecting": state.collecting,
                                   "indices": state.indices,
                                   **state.summary()}
                    yield (f"event: market\ndata: "
                           f"{json.dumps(payload, ensure_ascii=False)}\n\n")
                try:
                    kind, payload = q.get_nowait()
                    next_heartbeat = time.monotonic() + 15
                    yield (f"event: {kind}\ndata: "
                           f"{json.dumps(payload, ensure_ascii=False)}\n\n")
                except queue.Empty:
                    if time.monotonic() >= next_heartbeat:
                        next_heartbeat = time.monotonic() + 15
                        yield ": heartbeat\n\n"
                    await asyncio.sleep(0.05)
        finally:
            event_bus.unsubscribe(q)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache",
                                      "X-Accel-Buffering": "no"})


# ---- settings (persisted; downside anomaly switch default off) ----

@router.get("/api/v1/settings")
def get_settings():
    return {"downside_anomaly": bool(
        database.get_setting("downside_anomaly", False))}


@router.put("/api/v1/settings")
def put_settings(payload: dict = Body(...)):
    if "downside_anomaly" in payload:
        database.set_setting("downside_anomaly",
                             bool(payload["downside_anomaly"]))
    return get_settings()


# ---- watchlist (persisted) ----

@router.get("/api/v1/watchlist")
def watchlist():
    items = database.list_watchlist()
    with state.lock:
        for it in items:
            q = state.stocks.get(it["code"])
            it["quote"] = q
    return {"items": items}


@router.post("/api/v1/watchlist")
def add_watch(payload: dict = Body(...)):
    from ..services.symbols import normalize_ashare_symbol
    symbol = normalize_ashare_symbol(payload.get("symbol") or "")
    if not symbol:
        # Covers garbage and index symbols (sh000001 is not a stock;
        # its code collides with sz000001).
        raise HTTPException(400, "invalid symbol")
    code = symbol[-6:]
    database.add_watch(symbol, code, str(payload.get("name") or ""))
    return {"ok": True, "symbol": symbol}


@router.delete("/api/v1/watchlist/{symbol}")
def remove_watch(symbol: str):
    if not database.remove_watch(symbol.lower()):
        raise HTTPException(404, "not in watchlist")
    return {"ok": True}


# ---- 价格预警 (turn32 merge; remind only, never place orders) ----

@router.get("/api/v1/alerts")
def list_alerts(include_triggered: bool = True, symbol: str = ""):
    with state.lock:
        stocks = dict(state.stocks)
    # GET 只读：触发评估只由采集器按新行情执行（PR4）
    try:
        items = alert_svc.listing(stocks, include_triggered, symbol)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return {"items": items, "directions": list(alert_svc.DIRECTIONS),
            "disclaimer": alert_svc.DISCLAIMER}


@router.post("/api/v1/alerts", status_code=201)
def create_alert(payload: dict = Body(...)):
    with state.lock:
        stocks = dict(state.stocks)
    try:
        return alert_svc.create(
            payload.get("symbol"), payload.get("direction"),
            payload.get("price"), name=str(payload.get("name") or ""),
            note=str(payload.get("note") or ""), stocks=stocks,
            trigger_mode=str(payload.get("trigger_mode") or "touch"))
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.delete("/api/v1/alerts/{alert_id}")
def delete_alert(alert_id: int):
    if not alert_svc.remove(alert_id):
        raise HTTPException(404, "alert not found")
    return {"ok": True, "removed": alert_id}


@router.post("/api/v1/alerts/evaluate")
def evaluate_alerts():
    with state.lock:
        stocks = dict(state.stocks)
    triggered = alert_svc.evaluate(
        stocks,
        snapshot_id=(state.snapshot or {}).get("snapshot_id"),
        quote_time=state.quote_time)
    return {"triggered": triggered, "count": len(triggered),
            "disclaimer": alert_svc.DISCLAIMER}


# ---- 系统自检 + 自选推送摘要 (turn32 merge) ----

@router.get("/api/v1/system/selftest")
def system_selftest():
    # Diagnostics body unchanged, but a dead database is not a
    # 200: Docker HEALTHCHECK / CI smoke use curl -f and must
    # fail when the app is unusable. Other degradations (stale
    # quotes off-hours, one source down, collector disabled in
    # smoke) stay 200 so the sources page can show the detail.
    result = ops_svc.selftest(state)
    status = 200 if result["gate"]["ready"] else 503
    return JSONResponse(result, status_code=status)


@router.get("/api/v1/system/live")
def system_live():
    """Liveness only: the process answers. Touches no database,
    so a dead DB never masquerades as a dead process (and vice
    versa)."""
    return {"ok": True, "live": True,
            "collector_role": state.collector_role,
            "collecting": bool(state.collecting)}


@router.get("/api/v1/system/ready")
def system_ready():
    """Readiness: app usable (database ok). 503 blocks release /
    marks the container unhealthy; quote freshness is reported
    in the body but judged separately by /system/gate, so
    off-hours stale quotes never flap the healthcheck."""
    gate = ops_svc.release_gate(state)
    body = {**gate, "ok": gate["ready"]}
    return JSONResponse(body, status_code=200 if gate["ready"] else 503)


@router.get("/api/v1/system/gate")
def system_gate():
    """Release gate: ready AND (fresh quotes when required).
    503 when blocked; body names the blocking checks. Off-hours
    / holidays do not require fresh quotes; an explicitly
    disabled collector (CI smoke) waives freshness with the
    waiver stated in the body."""
    gate = ops_svc.release_gate(state)
    return JSONResponse(gate, status_code=200 if gate["ok"] else 503)


@router.get("/api/v1/system/acceptance")
def system_acceptance(date: str = ""):
    """Full-day intraday acceptance summary from recorded collector
    rounds (completeness, quote lag, fallbacks, lunch resume, close
    round). No recorded rounds -> insufficient_data."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    date = date or datetime.now(
        ZoneInfo("Asia/Shanghai")).date().isoformat()
    return acceptance_svc.summarize(date)


@router.get("/api/v1/briefings")
def list_briefings(limit: int = Query(30, ge=1, le=200)):
    """Locked 09:10/15:10 briefings (metadata; hash per record)."""
    return {"items": database.list_briefings(limit)}


@router.get("/api/v1/briefings/{briefing_id}")
def get_briefing(briefing_id: int):
    record = database.get_briefing(briefing_id)
    if record is None:
        raise HTTPException(404, "briefing not found")
    # Lock-and-verify: recompute SHA-256 over the stored payload.
    record["hash_verified"] = briefing_svc.verify(record)
    return record


@router.get("/api/v1/push/digest")
def push_digest(minutes: int = Query(30, ge=5, le=240),
                limit: int = Query(10, ge=1, le=50)):
    return ops_svc.push_digest(state, minutes=minutes, limit=limit)


# ---- online backup / restore ----

class _BackupFileResponse(FileResponse):
    """快照文件所有权归响应整个生命周期：未发送首块就断开、
    中途断开、正常完成，三种情况都清理临时快照。只靠分块
    生成器的 finally 时，生成器未开始就会遗留文件。"""

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            database.unlink_db_temp(self.path)


@router.get("/api/v1/system/backup")
def backup():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    path = database.export_backup_file()
    # Filename stamp in Asia/Shanghai regardless of host timezone
    # (Docker/UTC hosts otherwise name backups 8h behind local time).
    stamp = datetime.now(ZoneInfo("Asia/Shanghai")).strftime(
        "%Y%m%d-%H%M%S")
    return _BackupFileResponse(
        path, media_type="application/octet-stream",
        filename=f"guanlan-backup-{stamp}.db")


@router.post("/api/v1/system/restore")
async def restore(request: Request):
    # 按块写临时文件并设硬上限，大备份不整文件进内存
    # (GUANLAN_RESTORE_MAX_BYTES, default 1 GiB)。
    import os

    from .. import config as app_config
    cap = int(app_config.RESTORE_MAX_BYTES)
    fd, tmp = database.make_restore_temp()
    total = 0
    try:
        with os.fdopen(fd, "wb") as out:
            async for chunk in request.stream():
                total += len(chunk)
                if cap > 0 and total > cap:
                    raise HTTPException(
                        413,
                        f"backup too large: exceeds cap {cap} bytes")
                out.write(chunk)
        if not total:
            raise HTTPException(400, "empty upload")
        try:
            # 校验/迁移/复制是同步阻塞 I/O：转到工作线程，
            # 不占用事件循环（单 worker 的 SSE/其他请求不受
            # 大备份恢复阻塞）；恢复本身仍串行、保留回滚。
            await asyncio.to_thread(_restore_and_reload, tmp)
        except ValueError as e:
            if "too large" in str(e):
                raise HTTPException(413, str(e)) from e
            raise HTTPException(400, f"invalid backup: {e}") from e
    finally:
        database.unlink_db_temp(tmp)
    return {"ok": True, "settings": get_settings()}


def _restore_and_reload(tmp):
    database.restore_backup_file(tmp)
    # Reload caches/cooldowns from restored DB.
    from ..state import collector
    try:
        collector.alerts = database.load_cooldowns()
    except Exception:
        collector.alerts = {}
    with state.lock:
        state.anomalies = database.recent("anomaly_events", 100)
        state.news = sorted(database.recent("news_events", 100),
                            key=lambda n: n.get("time", ""), reverse=True)


# ---- chart data: minute breadth history + daily K ----

@router.get("/api/v1/market/history")
def market_history(limit: int = Query(240, ge=1, le=1000)):
    return {"items": database.minute_history(limit)}


@router.get("/api/v1/stock/{code}/kline")
def stock_kline(code: str, count: int = Query(120, ge=30, le=800)):
    try:
        sym, bars, source = bt.fetch_daily(code, count)
    except Exception as e:
        raise HTTPException(502, f"kline data failed: {e}") from e
    return {"symbol": sym, "source": source, "bars": bars}
