"""观澜 A股实时投研工作台 API.

Run: uvicorn app.main:app --host 127.0.0.1 --port 8000  (from backend/)
Routes live in app.api.* (market/knowledge/analysis/research/system);
shared runtime state in app.state. Serves frontend/dist at / when built.
"""
import os
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from . import config, database
from . import state as _state_mod
from .api import analysis, features, gaps, knowledge, market, research, system

# Re-exported for tests / monkeypatching (same module objects).
from .services import ai_analysis as ai  # noqa: F401
from .services.collector_lock import CollectorLock
from .state import apply_saved_summary, collector, collector_lock, readonly_refresher, state  # noqa: F401


@asynccontextmanager
async def lifespan(_app):
    # Serialise DB init/migrations across workers: two workers racing
    # Alembic on a fresh DB can kill one of them (observed 2026-12-03).
    _init_lock = CollectorLock(config.DB_PATH + ".init.lock")
    try:
        if not _init_lock.acquire(blocking=True, timeout=60):
            # 取锁超时绝不继续写库迁移，宁可启动失败。
            raise RuntimeError("数据库初始化锁等待超时，未执行迁移")
        database.init_db(config.DB_PATH)
    finally:
        _init_lock.release()
    state.anomalies = database.today_anomalies(100)
    state.news = sorted(database.recent("news_events", 100),
                        key=lambda n: n.get("time", ""), reverse=True)
    saved = database.load_state("market_summary")
    if saved:  # restore last snapshot summary across restarts
        apply_saved_summary(saved)
    if os.environ.get("GUANLAN_NO_COLLECT", "0") == "1":
        state.collector_role = "disabled"
    else:
        try:
            is_collector = collector_lock.acquire()
        except Exception:
            is_collector = False  # fail closed: never double-collect
        if is_collector:
            state.collector_role = "collector"
            collector.start()
        else:
            # Another worker collects; this one is read-only.
            state.collector_role = "readonly"
            _state_mod.readonly_stop = threading.Event()
            threading.Thread(target=readonly_refresher,
                             args=(_state_mod.readonly_stop,),
                             daemon=True).start()
    yield
    collector.stop()
    if _state_mod.readonly_stop is not None:
        _state_mod.readonly_stop.set()
    collector_lock.release()


app = FastAPI(title="观澜 A股实时投研工作台", version="0.2.0",
              lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173",
                   "http://127.0.0.1:5173"], allow_methods=["*"],
                   allow_headers=["*"])
for _router in (market.router, knowledge.router, analysis.router,
                research.router, system.router, features.router,
                gaps.router):
    app.include_router(_router)

_dist = os.path.join(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))), "frontend", "dist")
if os.path.isdir(_dist):
    app.mount("/", StaticFiles(directory=_dist, html=True), name="frontend")
