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
import json
import logging
import threading
import urllib.request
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


def _comparable_price(price, prior):
    """Current (raw) price expressed in the bars' price basis.

    Bars from fetch_daily carry qfq close/high/low plus raw_*
    unadjusted legs. Comparing the raw current price straight to
    qfq history fabricates returns across corporate actions (raw
    20 vs qfq 10 reads as +100%). Convert with the latest prior
    bar's factor qfq_close/raw_close instead. Adjusted-only bars
    (no raw leg) cannot be converted: return None so returns and
    range comparisons are labelled insufficient, never mixed.
    Plain bars without the adjusted flag are raw already."""
    if not price or not prior:
        return None, None, None
    latest = prior[-1]
    close, raw = _f(latest.get("close")), _f(latest.get("raw_close"))
    if close and raw:
        factor = close / raw
        basis = "qfq_adjusted" if latest.get("adjusted") \
            or close != raw else "raw_unadjusted"
        return price * factor, basis, factor
    if latest.get("adjusted"):
        return None, "insufficient_basis_mismatch", None
    return price, "raw_unadjusted", 1.0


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
                          moment=None, sources=None,
                          intraday_source=None,
                          intraday_interval_minutes=None):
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
    if pct is None and price and _f(quote.get("prev_close")):
        pct = round((price / _f(quote.get("prev_close")) - 1) * 100, 2)
    amount = _f(quote.get("amount"))
    bars = visible_bars(daily_bars, moment)
    today = moment.date().isoformat()
    # Prior completed sessions exclude a same-date (closed) bar:
    # today's move is measured against them, not inside them.
    prior = [b for b in bars
             if str(b.get("date") or b.get("day"))[:10] < today]
    closes = [_bar_close(b) for b in prior]
    missing = []
    # One price basis for every return/range comparison: convert
    # the raw current price into the bars' basis (see helper).
    price_cmp, price_basis, price_factor = \
        _comparable_price(price, prior)
    basis_mismatch = price_basis == "insufficient_basis_mismatch"
    if basis_mismatch:
        missing.append("现价与历史K线复权口径不可比"
                       "（历史K线缺未复权价换算），"
                       "走势收益与区间数据不足")

    def window_ret(n):
        if price_cmp and len(closes) >= n:
            return _ret(price_cmp, closes[-n])
        return None

    ret5, ret20 = window_ret(5), window_ret(20)
    if ret5 is None and not basis_mismatch:
        missing.append(f"近5日日K不足（已有{len(prior)}个交易日，"
                       "需5个）")
    if ret20 is None and not basis_mismatch:
        missing.append(f"近20日日K不足（已有{len(prior)}个交易日，"
                       "需20个）")

    def range_pos(n):
        # A 20/60-day range needs that many actual sessions; one
        # bar is not a 20-day range and cannot be "broken out" of.
        if len(prior) < n or not price_cmp:
            return None, None, None
        seg = prior[-n:]
        highs = [_f(b.get("high")) or _bar_close(b) for b in seg]
        lows = [_f(b.get("low")) or _bar_close(b) for b in seg]
        hi, lo = max(highs), min(lows)
        pos = round((price_cmp - lo) / (hi - lo) * 100, 1) \
            if hi > lo else None
        return pos, hi, lo

    pos20, high20, low20 = range_pos(20)
    pos60, high60, low60 = range_pos(60)
    if pos20 is None and not basis_mismatch:
        missing.append(f"近20日区间样本不足（已有{len(prior)}个"
                       "交易日，需20个）")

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
    idx_price_cmp, _idx_basis, _idx_factor = \
        _comparable_price(idx_price, idx_prior)
    idx_ret20 = _ret(idx_price_cmp, idx_closes[-20]) \
        if idx_price_cmp and len(idx_closes) >= 20 else None
    rel_index_20 = round(ret20 - idx_ret20, 2) \
        if ret20 is not None and idx_ret20 is not None else None
    if rel_index is None and rel_index_20 is None:
        missing.append("基准指数不可得")

    # Intraday segment: points/bars at/before the moment on its
    # date. Minute bars carry OHLC+volume (Sina 15-min fallback);
    # persisted snapshot points carry price+amount only. A bar
    # stamped after the moment (its interval ends later) never
    # enters a replay.
    points = []
    for p in intraday_points or []:
        stamp = str(p.get("time") or p.get("as_of")
                    or p.get("day") or "")
        if stamp[:10] != today:
            continue
        if stamp[11:19] and stamp[11:19] > moment.strftime("%H:%M:%S"):
            continue
        price_p = _f(p.get("price")) or _f(p.get("close"))
        if price_p:
            points.append({"time": stamp, "price": price_p,
                           "open": _f(p.get("open")),
                           "high": _f(p.get("high")),
                           "low": _f(p.get("low")),
                           "close": _f(p.get("close")),
                           "volume": _f(p.get("volume")),
                           "amount": _f(p.get("amount"))})
    points.sort(key=lambda p: p["time"])
    intra_high = max((p["high"] or p["price"] for p in points),
                     default=None)
    intra_low = min((p["low"] or p["price"] for p in points),
                    default=None)
    intra_last = points[-1]["price"] if points else None
    prev_close = _f(quote.get("prev_close"))
    high_pct = round((intra_high / prev_close - 1) * 100, 2) \
        if intra_high and prev_close else None
    last_pct = round((intra_last / prev_close - 1) * 100, 2) \
        if intra_last and prev_close else pct
    distance_to_high = round((1 - intra_last / intra_high) * 100, 2) \
        if intra_high and intra_last else None
    fade_pp = round(high_pct - last_pct, 2) \
        if high_pct is not None and last_pct is not None else None
    intraday = {
        "points": points, "count": len(points),
        "first_price": points[0]["price"] if points else None,
        "last_price": intra_last,
        "high": intra_high, "low": intra_low,
        "high_pct": high_pct,
        "near_high": bool(intra_high and intra_last
                          and intra_last >= intra_high * 0.99),
        "distance_to_high_pct": distance_to_high,
        "fade_pp": fade_pp,
        # Same shape rule as capital signals: >=3pp off the
        # intraday high is a spike-and-fade （冲高回落）.
        "spike_fade": bool(fade_pp is not None and fade_pp >= 3),
        "source": intraday_source
        or (sources or {}).get("intraday"),
        "interval_minutes": intraday_interval_minutes,
        "status": "ok" if points else "missing"}
    if not points:
        missing.append("今日分时不可得")

    # Classification: the same +4% day means different things after
    # a decline vs on a volume breakout of the 20-day range.
    breakout = bool(price_cmp and high20 and price_cmp > high20)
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
    elif (down_streak >= 3 or (ret20 is not None and ret20 <= -8)) \
            and pct is not None and pct > 0:
        # A rebound needs today actually rising; prior decline
        # alone is not a rebound.
        kind, label = "rebound_after_decline", "连续下跌后反弹"
        judgment = ("连续下跌后当日回升的反弹，"
                    + ("仍在近20日区间内，" if pos20 is not None
                       else "近20日区间样本不足，")
                    + "先看能否站稳并收复区间中部，不把反弹当反转")
        score_delta = -2.0
    elif (down_streak >= 3 or (ret20 is not None and ret20 <= -8)) \
            and pct is not None and pct < 0:
        kind, label = "decline_continuation", "连续下跌后延续下跌"
        judgment = ("连续下跌后当日仍下跌，弱势延续未见回升，"
                    "不把延续下跌当反弹，先排雷再谈左侧")
        score_delta = -4.0
    elif down_streak >= 3 or (ret20 is not None and ret20 <= -8):
        kind, label = "decline_no_rebound", "连续下跌后未见回升"
        judgment = ("连续下跌后当日未回升（涨跌为零或不可得），"
                    "反弹未确认，等当日回升再定姿态")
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
            "note": ("近20个已完成交易日（不含研究时点当日未收盘K线）"
                     if len(seg) >= 20 else
                     f"已有{len(seg)}个已完成交易日，近20日判断需"
                     "20个，样本不足")}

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
        _fact("intraday_high", intra_high, unit="元",
              direction=None),
        _fact("intraday_low", intra_low, unit="元",
              direction=None),
        _fact("intraday_fade", fade_pp, direction=None),
    ) if f]

    def pct_text(v):
        return f"{v:+.2f}%" if v is not None else "无数据"

    text = (
        f"走势对照（{segment['from']}至{segment['to']}，"
        f"已有{segment['sessions']}个已完成交易日"
        f"{'，近20日样本不足' if segment['sessions'] < 20 else ''}"
        f"）：{label}；"
        f"近5日涨跌{pct_text(ret5)}，近20日涨跌{pct_text(ret20)}，"
        f"价格在近20日区间位置"
        f"{f'{pos20:.1f}%' if pos20 is not None else '无数据'}"
        f"（区间{low20 if low20 is not None else '无数据'}至"
        f"{high20 if high20 is not None else '无数据'}"
        f"{'，前复权口径' if price_basis == 'qfq_adjusted' and price_factor not in (None, 1.0) else ''}），"
        f"同时间量比"
        f"{f'{volume_ratio:.2f}倍' if volume_ratio is not None else '无数据'}，"
        f"相对板块强弱{pct_text(rel_sector)}"
        f"{f'（{sector_name}）' if sector_name else ''}，"
        f"相对大盘强弱{pct_text(rel_index)}。"
        + (f"日内分时（{intraday['source'] or '来源未标注'}"
           f"{f'，{intraday_interval_minutes}分钟bar' if intraday_interval_minutes else ''}，"
           f"{len(points)}个点）：高{intra_high}、低{intra_low}，"
           f"{'贴近日高' if intraday['near_high'] else f'距日高{distance_to_high}%'}"
           f"{'，冲高回落' if intraday['spike_fade'] else ''}。"
           if points else "日内分时无数据。")
        if segment else
        f"走势对照：{label}；日K数据不足，近5日/20日涨跌与区间位置"
        "无数据，不编造。")
    return {
        "status": ("missing" if not prior else
                   "insufficient_data" if basis_mismatch
                   or len(prior) < 20 else "ok"),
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
        "price_basis": price_basis,
        "price_factor": price_factor,
        "comparable_price": round(price_cmp, 4)
        if price_cmp else None,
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

def parse_sina_minute_bars(text):
    """Sina CN_MarketData minute bars -> intraday points.

    Rows: {day: "YYYY-MM-DD HH:MM:SS", open/high/low/close/volume}
    stamped at the bar's end (first 15-min bar 09:45, last 15:00).
    Unadjusted prices. Empty/garbage payload -> []."""
    try:
        rows = json.loads(text)
    except (ValueError, TypeError):
        return []
    points = []
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        close = _f(r.get("close"))
        stamp = str(r.get("day") or "")
        if not close or len(stamp) < 16:
            continue
        points.append({"time": stamp, "price": close,
                       "open": _f(r.get("open")),
                       "high": _f(r.get("high")),
                       "low": _f(r.get("low")),
                       "close": close,
                       "volume": _f(r.get("volume"))})
    points.sort(key=lambda x: x["time"])
    return points


def fetch_sina_minute_bars(symbol, scale=15, datalen=128):
    """Public Sina minute K (no iFind connector involved).

    scale=15 verified live (scale=5 works, scale=1 returns empty);
    datalen=128 covers ~8 sessions of 15-min bars so a recent
    replay date is usually included. Caller cuts at the moment."""
    url = ("https://money.finance.sina.com.cn/quotes_service/api/"
           "json_v2.php/CN_MarketData.getKLineData"
           f"?symbol={symbol}&scale={scale}&ma=no&datalen={datalen}")
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0",
        "Referer": "https://finance.sina.com.cn"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        text = resp.read().decode("utf-8", "replace")
    return parse_sina_minute_bars(text)


def parse_ths_time(text):
    """THS public intraday (quotebridge JSONP) -> minute points.

    Payload: quotebridge_v6_time_hs_002439_last({"hs_002439":
    {date: "20261203", pre: "14.71", data: "0930,14.49,金额,
    均价,量;0931,...", dotsCount: 242}}) — one point per minute
    for the latest session only (no historical minute bars, no
    per-minute high/low; price is the minute's last price).
    This is the public web endpoint, not the iFind connector
    (no account/key involved). Garbage -> []."""
    raw = str(text or "").strip()
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        return []
    try:
        payload = json.loads(raw[start:end + 1])
    except ValueError:
        return []
    node = next((v for v in payload.values()
                 if isinstance(v, dict)), None) \
        if isinstance(payload, dict) else None
    if not node:
        return []
    day = str(node.get("date") or "")
    if len(day) != 8 or not day.isdigit():
        return []
    date = f"{day[:4]}-{day[4:6]}-{day[6:]}"
    points = []
    for row in str(node.get("data") or "").split(";"):
        f = row.split(",")
        if len(f) < 2 or len(f[0]) != 4 or not f[0].isdigit():
            continue
        price = _f(f[1])
        if not price:
            continue
        points.append({
            "time": f"{date} {f[0][:2]}:{f[0][2:]}:00",
            "price": price, "close": price,
            "amount": _f(f[2]) if len(f) > 2 else None,
            "avg_price": _f(f[3]) if len(f) > 3 else None,
            "volume": _f(f[4]) if len(f) > 4 else None})
    points.sort(key=lambda x: x["time"])
    return points


def fetch_ths_time(symbol):
    """Public THS intraday series for one stock (per-stock only,
    no batch endpoint; ~1.7-2.3s per request measured
    2026-12-03). Latest session only."""
    code = str(symbol or "")[-6:]
    url = f"https://d.10jqka.com.cn/v6/time/hs_{code}/last.js"
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0",
        "Referer": "https://stockpage.10jqka.com.cn/"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        text = resp.read().decode("utf-8", "replace")
    return parse_ths_time(text)


def _cached_ths(symbol, fetcher):
    key = ("ths_time", symbol)
    with _lock:
        hit = _cache.get(key)
    if hit and time.time() - hit[0] < 30:
        return hit[1]
    result = fetcher(symbol)
    with _lock:
        _cache[key] = (time.time(), result)
    return result


def _cached_minute(symbol, fetcher, scale=15, datalen=128):
    key = ("minute", symbol, scale, datalen)
    with _lock:
        hit = _cache.get(key)
    if hit and time.time() - hit[0] < 60:
        return hit[1]
    result = fetcher(symbol, scale, datalen)
    with _lock:
        _cache[key] = (time.time(), result)
    return result


def fetch_trend_context(quote, moment=None, sector=None,
                        index_quote=None, daily_fetcher=None,
                        intraday_fetcher=None, baseline_amount=None,
                        minute_fetcher=None, ths_fetcher=None):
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
        """Chain: persisted snapshots -> THS public 1-min series
        (latest session only, so only when its date is the
        moment's date) -> Sina 15-min bars (~8 sessions, covers
        recent replays). Each leg fails independently into the
        next. Returns (points, source, interval_minutes)."""
        attempts = []

        def attempt(source, granularity, status, reason=None):
            attempts.append({"segment": "intraday", "source": source,
                             "granularity": granularity,
                             "status": status,
                             "fallback_reason": reason})

        if intraday_fetcher is not None:
            got = intraday_fetcher(code, moment)
            if isinstance(got, tuple):
                attempt(got[1] or "provided", got[2], "used")
                return (*got, attempts)
            attempt("provided", None, "used")
            return got, "provided", None, attempts
        from .. import database
        points = database.intraday_stock_series(code, moment)
        if points:
            attempt("persisted_snapshot", "snapshot", "used")
            return points, "persisted_snapshot", None, attempts
        attempt("persisted_snapshot", "snapshot", "empty",
                "落库快照无该股分时点")
        if not symbol:
            return [], None, None, attempts
        ths_error = None
        try:
            ths = _cached_ths(symbol, ths_fetcher or fetch_ths_time)
        except Exception as e:
            logger.warning("ths intraday failed, trying sina",
                           exc_info=True)
            ths, ths_error = [], f"{type(e).__name__}: {e}"
        today = moment.date().isoformat()
        if ths and any(str(p.get("time") or "")[:10] == today
                       for p in ths):
            attempt("ths_time", "1min", "used")
            return ths, "ths_time", 1, attempts
        attempt("ths_time", "1min",
                "error" if ths_error else "skipped",
                ths_error or "同花顺仅最新交易日，与研究时点日期不一致")
        fetcher_m = minute_fetcher or fetch_sina_minute_bars
        try:
            bars = _cached_minute(symbol, fetcher_m)
        except Exception as e:
            attempt("sina_15min", "15min", "error",
                    f"{type(e).__name__}: {e}")
            return [], None, None, attempts
        attempt("sina_15min", "15min",
                "used" if bars else "empty",
                None if bars else "新浪15分钟bar无数据")
        return bars, "sina_15min" if bars else None, 15, attempts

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
    intra = results.get("intraday") or ([], None, None, [])
    if not isinstance(intra, tuple):
        intra = (intra, None, None, [])
    if intra[1]:
        sources["intraday"] = intra[1]
    # Unified per-segment source records: which provider, what
    # granularity, and why a fallback was used (daily_stock_analysis
    # style source management, surfaced in API + page).
    source_records = []
    if sources.get("daily"):
        source_records.append({
            "segment": "daily", "source": sources["daily"],
            "granularity": "1d", "status": "used",
            "fallback_reason": (
                "腾讯未复权腿失败，新浪未复权日K补raw腿"
                if "sina_raw" in str(sources["daily"]) else
                "腾讯K线失败，切新浪日K"
                if sources["daily"] == "sina" else None)})
    if sources.get("index_daily"):
        source_records.append({
            "segment": "index_daily",
            "source": sources["index_daily"], "granularity": "1d",
            "status": "used", "fallback_reason": None})
    if sources.get("sector"):
        source_records.append({
            "segment": "sector", "source": sources["sector"],
            "granularity": "snapshot", "status": "used",
            "fallback_reason": None})
    source_records.extend(intra[3] if len(intra) > 3 else [])
    ctx = compute_trend_context(
        quote, daily_bars=daily_bars,
        intraday_points=intra[0],
        intraday_source=intra[1],
        intraday_interval_minutes=intra[2],
        sector=sector, index_quote=index_quote,
        index_bars=index_bars,
        baseline_amount=results.get("baseline"),
        moment=moment, sources=sources)
    ctx["source_records"] = source_records
    if errors:
        ctx["errors"] = errors
        for name in errors:
            note = f"{name}数据源不可得"
            if note not in ctx["missing"]:
                ctx["missing"].append(note)
    return ctx
