"""Capital signals, financial check and backtest routes."""
from fastapi import APIRouter, HTTPException, Query

from ..services import backtest as bt
from ..services import capital as cap
from ..services import financial as fin
from ..services import stock_search
from ..state import state

router = APIRouter()


@router.get("/api/v1/capital/signals")
def capital_signals(force: bool = False):
    with state.lock:
        stocks = list(state.stocks.values())
    try:
        return cap.get_signals(stocks, force=force)
    except Exception as e:
        raise HTTPException(502, f"capital data failed: {e}")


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
        raise HTTPException(502, f"financial data failed: {e}")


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
        raise HTTPException(502, f"backtest data failed: {e}")
    return {"symbol": sym, "source": source, **result}
