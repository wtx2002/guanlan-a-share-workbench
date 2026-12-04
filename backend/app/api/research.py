"""Capital signals, financial check and backtest routes."""
import json

from fastapi import APIRouter, Body, HTTPException, Query

from .. import database
from ..services import backtest as bt
from ..services import capital as cap
from ..services import financial as fin
from ..services import fund_flow, picks_history, score_validation, stock_search
from ..state import state

router = APIRouter()


@router.get("/api/v1/capital/signals")
def capital_signals(force: bool = False):
    with state.lock:
        stocks = list(state.stocks.values())
    try:
        return cap.get_signals(stocks, force=force)
    except Exception as e:
        raise HTTPException(502, f"capital data failed: {e}") from e


@router.get("/api/v1/capital/fund-flow/{code}")
def capital_fund_flow(code: str, force: bool = False):
    """Per-stock 东财H5四档/主力净额 from the cached full-market
    fund-flow map (signals only carries tops + meta)."""
    code6 = "".join(ch for ch in code if ch.isdigit())[-6:]
    if len(code6) != 6:
        raise HTTPException(400, "invalid stock code")
    try:
        data = fund_flow.get_fund_flow(force=force)
    except Exception as e:
        raise HTTPException(502, f"fund flow data failed: {e}") from e
    row = (data.get("by_code") or {}).get(code6)
    return {"code": code6, "found": row is not None, "row": row,
            "source": data["source"], "basis": data["basis"],
            "updated_at": data["updated_at"], "stale": data["stale"],
            "complete": data["complete"], "total": data["total"],
            "fetched": data["fetched"]}


# ---- 单股财报核查: 三大报表规则核查 + 知识库fundamental引用 ----

@router.get("/api/v1/stock/{code}/financial-check")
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
        raise HTTPException(502, f"financial data failed: {e}") from e


# ---- M3: strategy lab backtest (research only, no auto trading) ----

@router.get("/api/v1/backtest/strategies")
def backtest_strategies():
    return {"items": [{"id": k, "label": v}
                      for k, v in bt.STRATEGIES.items()]}


@router.get("/api/v1/backtest")
def backtest(symbol: str, strategy: str = "ma_breakout",
             count: int = Query(320, ge=120, le=800)):
    if strategy not in bt.STRATEGIES:
        raise HTTPException(400, "unknown strategy")
    try:
        sym, bars, source = bt.fetch_daily(symbol, count)
        result = bt.run_backtest(bars, strategy, symbol=sym)
    except Exception as e:
        raise HTTPException(502, f"backtest data failed: {e}") from e
    return {"symbol": sym, "source": source, **result}


# ---- research hypotheses: falsifiable claims with audit trail ----

_HYPOTHESIS_ALIASES = {
    "confirm_condition": "confirm_conditions",
    "confirmation_conditions": "confirm_conditions",
    "refute_condition": "refute_conditions",
    "invalidation_conditions": "refute_conditions",
    "result": "outcome",
    "evidence": "evidence_refs",
}
_HYPOTHESIS_FIELDS = ("symbol", "code", "hypothesis",
                      "confirm_conditions", "refute_conditions",
                      "outcome", "status", "evidence_refs")


def _hypothesis_payload(payload):
    """Normalise aliases; only known fields pass through."""
    out = {}
    for key, value in (payload or {}).items():
        key = _HYPOTHESIS_ALIASES.get(key, key)
        if key in _HYPOTHESIS_FIELDS:
            out[key] = value
    if "symbol" in out and out["symbol"] is not None:
        out["symbol"] = str(out["symbol"]).strip().lower()
    if "code" in out and out["code"] is not None:
        out["code"] = str(out["code"]).strip()
    if not out.get("code") and out.get("symbol"):
        digits = "".join(ch for ch in out["symbol"] if ch.isdigit())
        if digits:
            out["code"] = digits[-6:]
    for field in ("hypothesis", "confirm_conditions",
                  "refute_conditions", "outcome"):
        if field in out and out[field] is not None:
            out[field] = str(out[field]).strip()
    return out


@router.post("/api/v1/research/hypotheses")
def create_hypothesis(payload: dict = Body(...)):
    fields = _hypothesis_payload(payload)
    if not fields.get("hypothesis"):
        raise HTTPException(400, "hypothesis text required")
    if not fields.get("symbol") and not fields.get("code"):
        raise HTTPException(400, "symbol or code required")
    try:
        return database.create_hypothesis(**fields)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.get("/api/v1/research/hypotheses")
def list_hypotheses(symbol: str = "", code: str = "", status: str = "",
                    limit: int = Query(100, ge=1, le=500)):
    try:
        items = database.list_hypotheses(
            symbol=symbol, code=code, status=status, limit=limit)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return {"items": items,
            "statuses": list(database.HYPOTHESIS_STATUSES)}


@router.get("/api/v1/research/hypotheses/{hypothesis_id}")
def get_hypothesis(hypothesis_id: int):
    item = database.get_hypothesis(hypothesis_id)
    if item is None:
        raise HTTPException(404, "hypothesis not found")
    return item


@router.patch("/api/v1/research/hypotheses/{hypothesis_id}")
def patch_hypothesis(hypothesis_id: int, payload: dict = Body(...)):
    fields = _hypothesis_payload(payload)
    if not fields:
        raise HTTPException(400, "no updatable fields")
    try:
        item = database.update_hypothesis(hypothesis_id, **fields)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    if item is None:
        raise HTTPException(404, "hypothesis not found")
    return item


@router.delete("/api/v1/research/hypotheses/{hypothesis_id}")
def delete_hypothesis(hypothesis_id: int):
    if not database.delete_hypothesis(hypothesis_id):
        raise HTTPException(404, "hypothesis not found")
    return {"ok": True}


# ---- picks board performance (1/5/20d vs benchmark) ----

# Injectable daily-bar fetcher seam (tests): None -> picks_history
# defaults to backtest.fetch_daily. Signature mirrors fetch_daily:
# fetcher(symbol, count) -> (symbol, bars, source).
DAILY_FETCHER = None

def _parse_prices_param(raw):
    """prices query param: JSON object {code: [closes...]}."""
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except ValueError:
        raise HTTPException(
            400, 'prices must be JSON like {"000001":[10.5,11.0]}') from None
    if not isinstance(parsed, dict):
        raise HTTPException(400, "prices must be a JSON object by code")
    return parsed


def _parse_benchmark_param(raw):
    """benchmark_prices: JSON list or comma-separated numbers."""
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return parsed
    except ValueError:
        pass
    try:
        return [float(x) for x in raw.split(",") if x.strip()]
    except ValueError:
        raise HTTPException(
            400, "benchmark_prices must be a JSON list or"
                 " comma-separated numbers") from None


def _board_performance(board, date, prices_by_code,
                       benchmark_entry_price, benchmark_prices,
                       benchmark_symbol=(
                           picks_history.DEFAULT_BENCHMARK_SYMBOL),
                       version=None):
    if board not in picks_history.BOARDS:
        raise HTTPException(400, "unknown board")
    date = date or (database.picks_dates(limit=1) or [""])[0]
    try:
        result = picks_history.board_performance(
            board, date, prices_by_code=prices_by_code,
            benchmark_entry_price=benchmark_entry_price,
            benchmark_prices=benchmark_prices,
            daily_fetcher=DAILY_FETCHER,
            benchmark_symbol=benchmark_symbol, version=version)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    if result is None:
        raise HTTPException(404, "no snapshot for date/board")
    return result


@router.get("/api/v1/research/picks/performance")
def picks_performance(board: str = "short", date: str = "",
                      prices: str = "", benchmark_prices: str = "",
                      benchmark_entry_price: float = None,
                      benchmark_symbol: str = (
                          picks_history.DEFAULT_BENCHMARK_SYMBOL),
                      version: int = None):
    """Without prices, each entry stock is tracked by independent
    daily bars (backtest.fetch_daily) matched to trading-calendar
    target dates (XSHG exchange-calendar sessions; calendar limits
    are stated in the response), falling back per stock to
    calendar-aligned stored snapshots with missing dates as None
    gaps, never shifted. Caller prices keep the positional
    contract. Benchmark: supplied entry+prices keep the original
    basis; when neither is supplied, index daily bars for
    benchmark_symbol (default sh000001) are used and named in
    benchmark_source. See method/calendar in the response."""
    return _board_performance(
        board, date, _parse_prices_param(prices),
        benchmark_entry_price, _parse_benchmark_param(benchmark_prices),
        benchmark_symbol, version=version)


@router.post("/api/v1/research/picks/performance")
def picks_performance_with_prices(payload: dict = Body(...)):
    """Body variant for caller-supplied series: {board?, date?,
    prices?: {code: [closes]}, benchmark_entry_price?,
    benchmark_prices?: [closes], benchmark_symbol?, version?}. prices omitted
    = independent daily bars with calendar-aligned stored-snapshot
    fallback; benchmark omitted = index daily bars (source named
    in the response)."""
    prices = payload.get("prices")
    if prices is not None and not isinstance(prices, dict):
        raise HTTPException(400, "prices must be an object by code")
    benchmark_prices = payload.get("benchmark_prices")
    if benchmark_prices is not None and not isinstance(
            benchmark_prices, list):
        raise HTTPException(400, "benchmark_prices must be a list")
    return _board_performance(
        str(payload.get("board") or "short"),
        str(payload.get("date") or ""), prices,
        payload.get("benchmark_entry_price"), benchmark_prices,
        str(payload.get("benchmark_symbol")
            or picks_history.DEFAULT_BENCHMARK_SYMBOL),
        version=payload.get("version"))


@router.get("/api/v1/research/archive")
def list_archive(symbol: str = Query(default=""),
                 kind: str = Query(default=""),
                 limit: int = Query(default=50)):
    """Evidence archive index (provenance only, no payload)."""
    return {"items": database.list_evidence_archive(symbol, kind, limit)}


@router.get("/api/v1/research/archive/{archive_id}")
def get_archive(archive_id: int):
    """Reopen an archived report/board with its original evidence,
    scoring/config versions and hash for verification."""
    from ..services import evidence_archive
    row = database.get_evidence_archive(archive_id)
    if not row:
        raise HTTPException(404, "archive record not found")
    row["hash_verified"] = (
        evidence_archive.evidence_hash(row["payload"])
        == row["evidence_hash"])
    return row


@router.get("/api/v1/research/picks/score-validation")
def picks_score_validation(board: str = "short", date_from: str = "",
                           date_to: str = "",
                           top_n: int = Query(10, ge=1, le=50),
                           cost_bps: float = Query(15, ge=0, le=200),
                           benchmark_symbol: str = (
                               picks_history.DEFAULT_BENCHMARK_SYMBOL)):
    """Out-of-sample: score ranking vs pct-only ranking vs benchmark
    on the same stored-board pool, 1/5/20d, with coverage + cost.
    Insufficient cohorts -> insufficient_data, no conclusion."""
    try:
        return score_validation.evaluate(
            board=board, date_from=date_from, date_to=date_to,
            top_n=top_n, cost_bps=cost_bps,
            daily_fetcher=DAILY_FETCHER,
            benchmark_symbol=benchmark_symbol)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
