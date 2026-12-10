"""Local financial-data MCP server (read-only, stdio JSON-RPC).

A thin Model Context Protocol layer over the existing service/API
functions so any MCP client (Claude Desktop/Code, Cursor, ...)
can query the local 观澜 data base in natural language without
the data leaving the machine. Hand-written JSON-RPC 2.0 over
stdio (initialize / ping / tools/list / tools/call) instead of
the official mcp SDK: zero new dependencies, nothing to add to
the lock files, and the surface is nine read-only tools.

Hard boundary: READ ONLY. No watchlist/alert/note writes, no
backup/restore, no order placement -- those routes exist in the
web API for the human at the keyboard and are deliberately not
exposed here. Tool results carry the same evidence/basis labels
as the API (snapshot_id, quote_time, credibility, 无数据
downgrade states); missing data is stated, never invented.

Run:  python -m app.mcp_server   (from backend/)
The process hydrates market summary/anomalies/news from SQLite
(the collector's persisted state); live full-market quotes come
from the collector snapshot when present, otherwise on-demand
search/financial/capital fetches behave exactly like the API.
"""
import json
import logging
import os
import sys
import time

from . import config, database
from .services.collector_lock import CollectorLock

logger = logging.getLogger(__name__)

SERVER_NAME = "guanlan"
SERVER_VERSION = "0.1.0"
# Protocol versions this implementation can speak; echo the
# client's when recognised, else answer with the newest known.
PROTOCOL_VERSIONS = ("2024-11-05", "2025-03-26", "2025-06-18")

_SYMBOL = {"type": "string",
           "description": "股票代码或带市场前缀，如 600519 / sh600519"}
_LIMIT = {"type": "integer", "minimum": 1, "maximum": 100,
          "description": "返回条数上限"}

TOOLS = [
    {"name": "market_snapshot",
     "description": "市场快照：指数、涨跌家数、成交额、涨停数、"
                    "行情时间与 snapshot_id（无数据明示）",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "stock_quote",
     "description": "单股行情与关联异动/新闻",
     "inputSchema": {"type": "object",
                     "properties": {"symbol": _SYMBOL},
                     "required": ["symbol"]}},
    {"name": "stock_card",
     "description": "个股分析卡：排雷核查、证据编号、降级锁、"
                    "大白话总结（规则引擎，缺数据封顶观察）",
     "inputSchema": {"type": "object",
                     "properties": {"symbol": _SYMBOL,
                                    "as_of": {"type": "string",
                                              "description":
                                              "可选回放截点 ISO 时间"}},
                     "required": ["symbol"]}},
    {"name": "financial_check",
     "description": "单股三大报表排雷核查（红黄线/无数据标注）",
     "inputSchema": {"type": "object",
                     "properties": {"symbol": _SYMBOL},
                     "required": ["symbol"]}},
    {"name": "watchlist",
     "description": "自选股列表及最新行情（只读）",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "news_events",
     "description": "近期新闻事件（带来源/可信度，传闻标注未证实）",
     "inputSchema": {"type": "object",
                     "properties": {"limit": _LIMIT}}},
    {"name": "knowledge_search",
     "description": "投研知识库检索（110 条 + 导入文档，带引用）",
     "inputSchema": {"type": "object",
                     "properties": {
                         "q": {"type": "string",
                               "description": "检索关键词"},
                         "category": {"type": "string",
                                      "description": "可选分类"}}}},
    {"name": "picks",
     "description": "AI 选股双榜快照（四维评分拆解与证据；"
                    "只读，不落库保存）",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "institution_signals",
     "description": "机构信号：龙虎榜机构席位、大宗折价、"
                    "量价进场/低吸/撤离推断（非真实账户）",
     "inputSchema": {"type": "object", "properties": {}}},
]


_REFRESH_INTERVAL_SEC = float(
    os.environ.get("GUANLAN_MCP_REFRESH_INTERVAL", "5.0"))
_last_refresh_ts = 0.0
_db_initialized = False


def _init_db_locked():
    """Serialize init_db with main.py via the same .init.lock."""
    global _db_initialized
    if _db_initialized:
        return
    init_lock = CollectorLock(config.DB_PATH + ".init.lock")
    try:
        if not init_lock.acquire(blocking=True, timeout=60):
            # 取锁超时绝不继续写库迁移；未标记已初始化，可重试。
            raise RuntimeError("数据库初始化锁等待超时，未执行迁移")
        database.init_db(config.DB_PATH)
        _db_initialized = True
    finally:
        init_lock.release()


def _refresh_state(*, force=False, now=None):
    """Re-hydrate summary/anomalies/news from SQLite (TTL-gated).

    Returns True when a refresh actually ran. Stdio is a
    single-threaded request/response loop, so on-demand TTL
    refresh avoids a background thread and idle DB polling.
    """
    global _last_refresh_ts
    ts = time.monotonic() if now is None else now
    if not force and _last_refresh_ts > 0 and \
            (ts - _last_refresh_ts) < _REFRESH_INTERVAL_SEC:
        return False
    from .state import apply_saved_summary, state
    state.anomalies = database.today_anomalies(100)
    state.news = sorted(database.recent("news_events", 100),
                        key=lambda n: str(n.get("time") or ""),
                        reverse=True)
    saved = database.load_state("market_summary")
    if saved:
        apply_saved_summary(saved)
    state.collector_role = "mcp-readonly"
    _last_refresh_ts = ts
    return True


def _hydrate():
    """Load collector-persisted summary/anomalies/news from DB."""
    _init_db_locked()
    _refresh_state(force=True)


def _call_tool(name, args):
    """Dispatch one read-only tool to the existing API functions."""
    from fastapi import HTTPException

    from .api import analysis, knowledge, market, research, system
    _refresh_state()
    args = args or {}
    try:
        if name == "market_snapshot":
            return market.overview()
        if name == "stock_quote":
            return market.stock_detail(str(args["symbol"]))
        if name == "stock_card":
            return analysis.analysis_card(
                str(args["symbol"]), as_of=args.get("as_of"))
        if name == "financial_check":
            return research.financial_check(str(args["symbol"]))
        if name == "watchlist":
            return system.watchlist()
        if name == "news_events":
            return market.events(
                limit=max(1, min(int(args.get("limit") or 50), 100)))
        if name == "knowledge_search":
            return knowledge.knowledge(
                category=str(args.get("category") or ""),
                q=str(args.get("q") or ""))
        if name == "picks":
            return analysis._get_picks()
        if name == "institution_signals":
            return research.capital_signals()
    except HTTPException as exc:
        return {"error": exc.detail, "status": exc.status_code,
                "data_status": "unavailable"}
    raise ValueError(f"unknown tool: {name}")


def handle(request):
    """One JSON-RPC request dict -> response dict or None
    (notifications get no response)."""
    method = request.get("method") or ""
    req_id = request.get("id")
    params = request.get("params") or {}
    if req_id is None:  # notification, e.g. notifications/initialized
        return None
    try:
        if method == "initialize":
            asked = params.get("protocolVersion")
            version = asked if asked in PROTOCOL_VERSIONS \
                else PROTOCOL_VERSIONS[-1]
            result = {
                "protocolVersion": version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": SERVER_NAME,
                               "version": SERVER_VERSION},
                "instructions": "观澜本地投研数据（只读）。"
                                "缺数据明示无数据，传闻未证实，"
                                "资金/量价为统计推断非真实账户；"
                                "不下单、不写数据。",
            }
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "tools/call":
            name = params.get("name") or ""
            if name not in {t["name"] for t in TOOLS}:
                raise ValueError(f"unknown tool: {name}")
            payload = _call_tool(name, params.get("arguments"))
            result = {
                "content": [{"type": "text",
                             "text": json.dumps(
                                 payload, ensure_ascii=False,
                                 default=str)}],
                "structuredContent": payload
                if isinstance(payload, dict) else {"items": payload},
                "isError": bool(isinstance(payload, dict)
                                and payload.get("error")),
            }
        else:
            return {"jsonrpc": "2.0", "id": req_id,
                    "error": {"code": -32601,
                              "message": f"method not found: {method}"}}
    except Exception as exc:  # protocol error, server stays up
        logger.warning("mcp handle failed", exc_info=True)
        return {"jsonrpc": "2.0", "id": req_id,
                "error": {"code": -32603,
                          "message": f"{type(exc).__name__}: {exc}"}}
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def serve(stdin=None, stdout=None):
    """Stdio loop: one JSON-RPC message per line."""
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    _hydrate()
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except ValueError:
            continue  # not JSON-RPC; ignore rather than crash
        response = handle(request)
        if response is not None:
            stdout.write(json.dumps(response, ensure_ascii=False,
                                    default=str) + "\n")
            stdout.flush()


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)
    serve()
