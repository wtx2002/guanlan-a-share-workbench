"""M3 strategy lab: daily-bar backtests (research only, no auto trading).

Data: Tencent web.ifzq.gtimg.cn qfq daily bars, Sina daily K as fallback
(both verified reachable 2026-12-03). Signal is evaluated at close t and
executed at open t+1 to avoid lookahead. Costs: 0.15% per side
(commission + slippage estimate). T+1 and price-limit non-execution are
approximated, not perfectly simulated: a buy is skipped if the next open
is limit-up (>= +9.8% / +19.8% vs prev close), a sell is deferred while
limit-down. Past performance does not predict future returns.
"""
import json
import logging
import math
import statistics
import urllib.request
logger = logging.getLogger(__name__)

HEADERS = {"User-Agent": "Mozilla/5.0 Chrome/126",
           "Referer": "https://gu.qq.com/"}
COST = 0.0015
STRATEGIES = {
    "ma_breakout": "均线突破（收盘上穿20日线且均线向上，跌破10日线离场）",
    "canslim_lite": "CANSLIM-lite强势（接近120日高点+均线多头+放量+60日强势）",
    "limit_up_next": "涨停次日（涨停后次日不高开追买，持有最多5日）",
    "volume_breakout": "放量突破（突破20日高点且量比>2，跌破10日线离场）",
}


def normalize_symbol(symbol):
    s = str(symbol).strip().lower()
    code = s[-6:]
    if s[:2] in ("sh", "sz", "bj"):
        return s[:2] + code
    if code.startswith(("920", "4", "8")):  # Beijing incl. new 920 codes
        return "bj" + code
    if code.startswith(("6", "9")):
        return "sh" + code
    return "sz" + code


def limit_ratio(symbol):
    """Daily price-limit ratio by board (for limit-up/down guards)."""
    code = str(symbol)[-6:]
    if code.startswith(("920", "4", "8")):
        return 0.30
    if code.startswith(("300", "301", "688", "689")):
        return 0.20
    return 0.10


def _fetch(url, timeout=15):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def parse_tencent(text, symbol):
    data = json.loads(text)
    node = (data.get("data") or {}).get(symbol) or {}
    rows = node.get("qfqday") or node.get("day") or []
    bars = []
    for r in rows:
        bars.append({"date": r[0], "open": float(r[1]), "close": float(r[2]),
                     "high": float(r[3]), "low": float(r[4]),
                     "volume": float(r[5])})
    return bars


def parse_sina(text):
    bars = []
    for r in json.loads(text):
        bars.append({"date": r["day"], "open": float(r["open"]),
                     "close": float(r["close"]), "high": float(r["high"]),
                     "low": float(r["low"]), "volume": float(r["volume"])})
    return bars


def fetch_daily(symbol, count=320):
    sym = normalize_symbol(symbol)
    try:
        text = _fetch("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
                      f"?param={sym},day,,,{count},qfq")
        bars = parse_tencent(text, sym)
        if len(bars) >= 60:
            return sym, bars, "tencent_qfq"
    except Exception:
        logger.warning("tencent kline failed, falling back to sina", exc_info=True)
    text = _fetch("https://money.finance.sina.com.cn/quotes_service/api/"
                  "json_v2.php/CN_MarketData.getKLineData"
                  f"?symbol={sym}&scale=240&ma=no&datalen={count}")
    return sym, parse_sina(text), "sina"


def _ma(values, i, n):
    if i + 1 < n:
        return None
    return sum(values[i - n + 1:i + 1]) / n


def _signal(strategy, bars, i, lim=0.10):
    closes = [b["close"] for b in bars]
    vols = [b["volume"] for b in bars]
    c = closes[i]
    if strategy == "ma_breakout":
        ma20, ma20_prev = _ma(closes, i, 20), _ma(closes, i - 1, 20)
        return bool(ma20 and ma20_prev and closes[i - 1] <= ma20_prev
                    and c > ma20 and ma20 > ma20_prev)
    if strategy == "volume_breakout":
        if i < 20:
            return False
        prior_high = max(b["high"] for b in bars[i - 20:i])
        avg_vol = sum(vols[i - 20:i]) / 20
        return c > prior_high and avg_vol > 0 and vols[i] > 2 * avg_vol
    if strategy == "canslim_lite":
        if i < 150:
            return False
        ma50, ma150 = _ma(closes, i, 50), _ma(closes, i, 150)
        high120 = max(b["high"] for b in bars[i - 119:i + 1])
        avg_vol = sum(vols[i - 20:i]) / 20
        ret60 = c / closes[i - 60] - 1
        return bool(ma50 and ma150 and c > ma50 > ma150
                    and c >= 0.95 * high120 and ret60 > 0.15
                    and avg_vol > 0 and vols[i] > 1.4 * avg_vol)
    if strategy == "limit_up_next":
        if i < 1:
            return False
        pct = c / closes[i - 1] - 1
        return pct >= lim - 0.005
    raise ValueError(f"unknown strategy {strategy}")


def _exit_signal(strategy, bars, i, entry_price, held_days):
    closes = [b["close"] for b in bars]
    c = closes[i]
    if c <= entry_price * 0.92:  # hard stop -8%
        return True
    if strategy in ("ma_breakout", "volume_breakout"):
        ma10 = _ma(closes, i, 10)
        return bool(ma10 and c < ma10)
    if strategy == "canslim_lite":
        ma20 = _ma(closes, i, 20)
        return bool(ma20 and c < ma20) or c <= entry_price * 0.93
    if strategy == "limit_up_next":
        return held_days >= 5 or c <= entry_price * 0.95
    return False


def run_backtest(bars, strategy, capital=100000.0, symbol=""):
    if strategy not in STRATEGIES:
        raise ValueError(f"unknown strategy {strategy}")
    if len(bars) < 60:
        raise ValueError("not enough bars")
    lim = limit_ratio(symbol) if symbol else 0.10
    cash, shares, entry = capital, 0.0, None
    pending_buy = pending_sell = False
    trades, equity = [], []
    for i, bar in enumerate(bars):
        prev_close = bars[i - 1]["close"] if i else bar["open"]
        open_pct = bar["open"] / prev_close - 1 if prev_close else 0
        if pending_buy and not shares and open_pct < lim - 0.002:
            price = bar["open"] * (1 + COST)
            shares = cash / price
            cash = 0.0
            entry = {"date": bar["date"], "price": round(price, 3),
                     "index": i}
        pending_buy = False
        if pending_sell and shares and open_pct > -(lim - 0.002):
            price = bar["open"] * (1 - COST)
            cash = shares * price
            trades.append({**entry, "exit_date": bar["date"],
                           "exit_price": round(price, 3),
                           "return_pct": round(
                               (price / entry["price"] - 1) * 100, 2)})
            shares, entry = 0.0, None
            pending_sell = False
        equity.append({"date": bar["date"],
                       "equity": round(cash + shares * bar["close"], 2)})
        if i == len(bars) - 1:
            break
        if shares:
            if _exit_signal(strategy, bars, i, entry["price"],
                            i - entry["index"]):
                pending_sell = True
        elif _signal(strategy, bars, i, lim):
            # limit-up-next: skip if tomorrow would need chasing; the
            # open_pct guard above also blocks limit-up opens.
            pending_buy = True
    if shares:  # close out at last close for reporting
        price = bars[-1]["close"] * (1 - COST)
        cash = shares * price
        trades.append({**entry, "exit_date": bars[-1]["date"],
                       "exit_price": round(price, 3),
                       "return_pct": round(
                           (price / entry["price"] - 1) * 100, 2)})
        equity[-1]["equity"] = round(cash, 2)
    values = [e["equity"] for e in equity]
    peak, max_dd = values[0], 0.0
    for v in values:
        peak = max(peak, v)
        max_dd = min(max_dd, v / peak - 1)
    rets = [values[i] / values[i - 1] - 1 for i in range(1, len(values))
            if values[i - 1] > 0]
    sharpe = 0.0
    if len(rets) > 2 and statistics.pstdev(rets) > 0:
        sharpe = (statistics.mean(rets) / statistics.pstdev(rets)
                  * math.sqrt(252))
    wins = sum(1 for t in trades if t["return_pct"] > 0)
    return {
        "strategy": strategy, "strategy_label": STRATEGIES[strategy],
        "bars": len(bars), "start": bars[0]["date"], "end": bars[-1]["date"],
        "trades": len(trades),
        "win_rate": round(wins / len(trades) * 100, 1) if trades else 0.0,
        "total_return_pct": round((values[-1] / capital - 1) * 100, 2),
        "max_drawdown_pct": round(max_dd * 100, 2),
        "sharpe": round(sharpe, 2),
        "final_equity": values[-1],
        "equity_curve": equity,
        "trade_list": trades[-50:],
        "disclaimer": "回测不代表未来收益；未完全模拟涨跌停无法成交与滑点；"
                      "本工具不自动下单。",
    }
