"""走势对照 (trend context) for the analysis card / report.

Before a card or report is built, read the stock's recent daily
bars (20-60 sessions), today's intraday segment, its sector and a
benchmark index, and compute checkable structure: 5/20-day change,
position inside the recent range, same-time volume ratio, and
relative strength vs sector / benchmark. The result is structured
evidence (facts with metric/value/unit/direction) so rule and LLM
reports cite the same numbers the validator checks.

Historical replay is cut at the research moment: daily bars after
the moment's date never enter, the moment-date bar only counts
once the session has closed (its final close is unknowable
intraday), intraday points stop at the moment, and sector/index
quotes must be timestamped at/before it. Anything unavailable is
labelled missing with a reason — never fabricated.

Research aid only: not investment advice, never auto-trades.
"""
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time as dtime
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)
TZ = ZoneInfo("Asia/Shanghai")
BENCHMARK_SYMBOL = "sh000001"
BENCHMARK_NAME = "上证指数"

_cache = {}
_lock = threading.Lock()
CACHE_TTL = 300


def _f(v):
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def _parse_moment(value):
    if value is None:
        return datetime.now(TZ)
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=TZ)
    text = str(value).strip().replace("T", " ")[:19]
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=TZ)
        except ValueError:
            continue
    return datetime.now(TZ)


def _bar_close(bar):
    # Qfq close drives trend shape (consistent series); raw close
    # only when that is all the bar carries.
    return _f(bar.get("close")) or _f(bar.get("raw_close"))


def visible_bars(bars, moment):
    """Completed daily bars visible at the research moment.

    Bars after the moment's date are excluded; the moment-date bar
    counts only after the close (15:00), because before that its
    final close/high/low are future information in a replay."""
    moment = _parse_moment(moment)
    today = moment.date().isoformat()
    closed = moment.time() >= dtime(15, 0)
    out = []
    for bar in bars or []:
        if not isinstance(bar, dict):
            continue
        day = str(bar.get("date") or bar.get("day") or "")[:10]
        if len(day) != 10 or day > today:
            continue
        if day == today and not closed:
            continue
        if _bar_close(bar):
            out.append(bar)
    out.sort(key=lambda b: str(b.get("date") or b.get("day"))[:10])
    return out


def _ret(price, base):
    if price and base:
        return round((price / base - 1) * 100, 2)
    return None


def _fact(metric, value, unit="%", direction=None):
    if value is None:
        return None
    if direction is None and unit == "%":
        direction = "up" if value > 0 else "down" if value < 0 \
            else "flat"
    return {"metric": metric, "value": abs(round(value, 4)),
            "unit": unit, "direction": direction}


def compute_trend_context(quote, daily_bars=None, intraday_points=None,
                          sector=None, index_quote=None,
                          index_bars=None, baseline_amount=None,
                          moment=None, sources=None):
    """Pure trend computation over already-fetched inputs.

    quote: today's row (price/pct/amount/open/high/low/prev_close).
    daily_bars: recent bars (any dates; cut at moment here).
    intraday_points: [{time, price, amount}] for the moment's date.
    sector: {name, pct} or None. index_quote: {name, pct} or None;
    index_bars: benchmark daily bars for 5/20d relative strength.
    baseline_amount: historical same-time amount for volume ratio.
    """
    moment = _parse_moment(moment)
    quote = quote or {}
    price, pct = _f(quote.get("price")), _f(quote.get("pct"))
    amount = _f(quote.get("amount"))
    bars = visible_bars(daily_bars, moment)
    today = moment.date().isoformat()
    # Prior completed sessions exclude a same-date (closed) bar:
    # today's move is measured against them, not inside them.
    prior = [b for b in bars
             if str(b.get("date") or b.get("day"))[:10] < today]
    closes = [_bar_close(b) for b in prior]
    missing = []

    def window_ret(n):
        if price and len(closes) >= n:
            return _ret(price, closes[-n])
        return None

    ret5, ret20 = window_ret(5), window_ret(20)
    if ret5 is None:
        missing.append("近5日日K不足")
    if ret20 is None:
        missing.append("近20日日K不足")

    def range_pos(n):
        seg = prior[-n:]
        if not seg or not price:
            return None, None, None
        highs = [_f(b.get("high")) or _bar_close(b) for b in seg]
        lows = [_f(b.get("low")) or _bar_close(b) for b in seg]
        hi, lo = max(highs), min(lows)
        pos = round((price - lo) / (hi - lo) * 100, 1) \
            if hi > lo else None
        return pos, hi, lo

    pos20, high20, low20 = range_pos(20)
    pos60, high60, low60 = range_pos(60)
    if pos20 is None:
        missing.append("近20日区间不可得")

    # Consecutive down closes immediately before today.
    down_streak = 0
    for i in range(len(closes) - 1, 0, -1):
        if closes[i] < closes[i - 1]:
            down_streak += 1
        else:
            break

    volume_ratio = round(amount / baseline_amount, 3) \
        if amount and baseline_amount else None
    if volume_ratio is None:
        missing.append("同时间量比基线不可得")

    sector_pct = _f((sector or {}).get("pct")) \
        if sector else _f(quote.get("sector_pct"))
    sector_name = (sector or {}).get("name") \
        or quote.get("sector_name") or ""
    rel_sector = round(pct - sector_pct, 2) \
        if pct is not None and sector_pct is not None else None
    if rel_sector is None:
        missing.append("所属板块涨幅不可得")

    index_pct = _f((index_quote or {}).get("pct"))
    rel_index = round(pct - index_pct, 2) \
        if pct is not None and index_pct is not None else None
    idx_prior = [b for b in visible_bars(index_bars, moment)
                 if str(b.get("date") or b.get("day"))[:10] < today]
    idx_closes = [_bar_close(b) for b in idx_prior]
    idx_price = _f((index_quote or {}).get("price")) \
        or (idx_closes[-1] if idx_closes else None)
    idx_ret20 = _ret(idx_price, idx_closes[-20]) \
        if len(idx_closes) >= 20 else None
    rel_index_20 = round(ret20 - idx_ret20, 2) \
        if ret20 is not None and idx_ret20 is not None else None
    if rel_index is None and rel_index_20 is None:
        missing.append("基准指数不可得")

    # Intraday segment: points at/before the moment on its date.
    points = []
    for p in intraday_points or []:
        stamp = str(p.get("time") or p.get("as_of") or "")
        if stamp[:10] != today:
            continue
        if stamp[11:19] and stamp[11:19] > moment.strftime("%H:%M:%S"):
            continue
        if _f(p.get("price")):
            points.append({"time": stamp,
                           "price": _f(p.get("price")),
                           "amount": _f(p.get("amount"))})
    points.sort(key=lambda p: p["time"])
    intraday = {"points": points, "count": len(points),
                "first_price": points[0]["price"] if points else None,
                "last_price": points[-1]["price"] if points else None,
                "status": "ok" if points else "missing"}
    if not points:
        missing.append("今日分时不可得")

    # Classification: the same +4% day means different things after
    # a decline vs on a volume breakout of the 20-day range.
    breakout = bool(price and high20 and price > high20)
    volume_confirmed = bool(volume_ratio is not None
                            and volume_ratio >= 1.2)
    if breakout and volume_confirmed:
        kind, label = "volume_breakout", "放量突破近20日区间"
        judgment = ("放量突破近20日区间上沿，趋势确认强于单日涨幅，"
                    "右侧跟随待回踩确认，不追高开")
        score_delta = 6.0
    elif breakout:
        kind, label = "breakout_unconfirmed", "突破近20日区间待量能确认"
        judgment = ("价格突破近20日区间上沿但量能未确认"
                    "（同时间量比不足或不可得），先观察承接")
        score_delta = 2.0
    elif down_streak >= 3 or (ret20 is not None and ret20 <= -8):
        kind, label = "rebound_after_decline", "连续下跌后反弹"
        judgment = ("连续下跌后的反弹，仍在近20日区间内，"
                    "先看能否站稳并收复区间中部，不把反弹当反转")
        score_delta = -2.0
    elif pos20 is not None and pos20 >= 80:
        kind, label = "near_range_high", "贴近近20日区间上沿"
        judgment = "贴近近20日区间上沿未突破，防冲高回落与筹码拥挤"
        score_delta = 0.0
    elif pos20 is not None and pos20 <= 20:
        kind, label = "near_range_low", "贴近近20日区间下沿"
        judgment = "贴近近20日区间下沿，弱势未扭转，先排雷再谈左侧"
        score_delta = -2.0
    elif pos20 is not None:
        kind, label = "range_mid", "近20日区间内运行"
        judgment = "近20日区间内运行，方向未确认，等突破或跌破区间再定姿态"
        score_delta = 0.0
    else:
        kind, label = "insufficient_data", "走势数据不足"
        judgment = "日K走势数据不足，不以单日涨幅判断趋势，判断降级"
        score_delta = 0.0

    segment = None
    if prior:
        seg = prior[-20:]
        segment = {
            "from": str(seg[0].get("date") or seg[0].get("day"))[:10],
            "to": str(seg[-1].get("date")
                      or seg[-1].get("day"))[:10],
            "sessions": len(seg),
            "note": "近20个已完成交易日（不含研究时点当日未收盘K线）"}

    facts = [f for f in (
        _fact("return_5d", ret5), _fact("return_20d", ret20),
        _fact("range_position_20d", pos20, direction=None),
        _fact("volume_ratio", volume_ratio, unit="倍",
              direction=None),
        _fact("relative_sector", rel_sector),
        _fact("relative_index", rel_index),
        _fact("relative_index_20d", rel_index_20),
        _fact("sector_pct_change", sector_pct),
        _fact("index_pct_change", index_pct),
        _fact("high_price", high20, unit="元", direction=None),
        _fact("low_price", low20, unit="元", direction=None),
    ) if f]

    def pct_text(v):
        return f"{v:+.2f}%" if v is not None else "无数据"

    text = (
        f"走势对照（{segment['from']}至{segment['to']}近"
        f"{segment['sessions']}个已完成交易日）：{label}；"
        f"近5日涨跌{pct_text(ret5)}，近20日涨跌{pct_text(ret20)}，"
        f"价格在近20日区间位置"
        f"{f'{pos20:.1f}%' if pos20 is not None else '无数据'}"
        f"（区间{low20 if low20 is not None else '无数据'}至"
        f"{high20 if high20 is not None else '无数据'}），"
        f"同时间量比"
        f"{f'{volume_ratio:.2f}倍' if volume_ratio is not None else '无数据'}，"
        f"相对板块强弱{pct_text(rel_sector)}"
        f"{f'（{sector_name}）' if sector_name else ''}，"
        f"相对大盘强弱{pct_text(rel_index)}。"
        if segment else
        f"走势对照：{label}；日K数据不足，近5日/20日涨跌与区间位置"
        "无数据，不编造。")
    return {
        "status": "ok" if prior else "missing",
        "kind": kind, "label": label, "judgment": judgment,
        "score_delta": score_delta,
        "research_as_of": moment.isoformat(timespec="seconds"),
        "segment": segment,
        "return_5d_pct": ret5, "return_20d_pct": ret20,
        "range_position_20d_pct": pos20,
        "range_high_20d": high20, "range_low_20d": low20,
        "range_position_60d_pct": pos60,
        "range_high_60d": high60, "range_low_60d": low60,
        "down_streak": down_streak,
        "breakout_20d": breakout,
        "volume_ratio": volume_ratio,
        "volume_confirmed": volume_confirmed,
        "sector_name": sector_name, "sector_pct": sector_pct,
        "relative_sector_pp": rel_sector,
        "benchmark": (index_quote or {}).get("name")
        or BENCHMARK_NAME,
        "index_pct": index_pct, "relative_index_pp": rel_index,
        "index_return_20d_pct": idx_ret20,
        "relative_index_20d_pp": rel_index_20,
        "intraday": intraday,
        "daily_sessions": len(prior),
        "missing": missing,
        "sources": sources or {},
        "facts": facts, "text": text,
    }


def _cached_daily(symbol, fetcher, count=80):
    key = (symbol, count)
    with _lock:
        hit = _cache.get(key)
    if hit and time.time() - hit[0] < CACHE_TTL:
        return hit[1]
    result = fetcher(symbol, count)
    with _lock:
        _cache[key] = (time.time(), result)
    return result


def fetch_trend_context(quote, moment=None, sector=None,
                        index_quote=None, daily_fetcher=None,
                        intraday_fetcher=None, baseline_amount=None):
    """Gather daily/intraday/sector/index inputs, then compute.

    Every leg fails independently into labelled missing data; the
    card still builds. Daily bars are fetched 80 sessions and cut
    at the moment inside compute_trend_context."""
    from . import backtest
    moment = _parse_moment(moment)
    quote = quote or {}
    symbol = str(quote.get("symbol") or "")
    code = str(quote.get("code") or symbol[-6:])
    fetcher = daily_fetcher or backtest.fetch_daily
    sources, errors = {}, {}

    def daily(sym):
        _sym, bars, source = _cached_daily(sym, fetcher)
        return bars, source

    def intraday():
        if intraday_fetcher is not None:
            return intraday_fetcher(code, moment)
        from .. import database
        return database.intraday_stock_series(code, moment)

    def baseline():
        if baseline_amount is not None:
            return baseline_amount
        from .. import database
        base, _meta = database.same_time_amount_baseline(moment)
        return base.get(code)

    jobs = {}
    with ThreadPoolExecutor(max_workers=4) as ex:
        if symbol:
            jobs["daily"] = ex.submit(daily, symbol)
        jobs["index"] = ex.submit(daily, BENCHMARK_SYMBOL)
        jobs["intraday"] = ex.submit(intraday)
        jobs["baseline"] = ex.submit(baseline)
        results = {}
        for name, fut in jobs.items():
            try:
                results[name] = fut.result(timeout=25)
            except Exception as e:
                logger.warning("trend %s fetch failed", name,
                               exc_info=True)
                results[name] = None
                errors[name] = f"{type(e).__name__}: {e}"
    daily_bars, index_bars = [], []
    if results.get("daily"):
        daily_bars, sources["daily"] = results["daily"]
    if results.get("index"):
        index_bars, sources["index_daily"] = results["index"]
    if sector:
        sources["sector"] = sector.get("source") or "provided"
    if index_quote:
        sources["index_quote"] = index_quote.get("source") \
            or "provided"
    ctx = compute_trend_context(
        quote, daily_bars=daily_bars,
        intraday_points=results.get("intraday") or [],
        sector=sector, index_quote=index_quote,
        index_bars=index_bars,
        baseline_amount=results.get("baseline"),
        moment=moment, sources=sources)
    if errors:
        ctx["errors"] = errors
        for name in errors:
            note = f"{name}数据源不可得"
            if note not in ctx["missing"]:
                ctx["missing"].append(note)
    return ctx
