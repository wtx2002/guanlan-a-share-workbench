"""M3 strategy lab: daily-bar backtests (research only, no auto trading).

Data: Tencent web.ifzq.gtimg.cn daily bars fetched BOTH unadjusted
(raw, for execution) and qfq-adjusted (for indicators), merged by
date; Sina daily K (unadjusted) as fallback. Adjusted-only bars are
flagged adjusted=True and never fill: missing raw open means
unfilled, never a fallback to the adjusted series. Signal is evaluated at close t and
executed at open t+1 to avoid lookahead. Costs: 0.15% per side
(commission + slippage estimate), configurable. Signal, intended
order and unfilled reason are recorded separately (PR2). A position
still open on the last bar is marked to market only: it never counts
as a realised trade, in trade count or in win rate. Adjusted prices
drive indicators; raw_open/raw_close, when present, drive execution.
Historical suspension/ST/board status is only as good as the bar
feed (suspended flag / zero volume, st parameter); where the feed
lacks it, that limitation is stated in the result.
"""
import json
import logging
import math
import statistics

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


def limit_ratio(symbol, date="", st=False):
    """Daily price-limit ratio by board AND historical date.

    ChiNext (300/301) was 10% before the 2020-08-24 reform, 20%
    after; STAR (688/689) 20% since its 2019-07-22 launch; Beijing
    30% since the BSE opened 2021-11-15 (10% on the old NEEQ select
    tier before). ST main-board 5% when st is known for that date;
    per-bar st flags override the run-level parameter. Where the
    feed lacks historical ST/suspension status this is stated in
    the result limitations, not guessed."""
    code = str(symbol)[-6:]
    d = str(date or "")[:10]
    if code.startswith(("920", "4", "8")):
        return 0.30 if (not d or d >= "2021-11-15") else 0.10
    if code.startswith(("300", "301")):
        return 0.20 if (not d or d >= "2020-08-24") else 0.10
    if code.startswith(("688", "689")):
        return 0.20
    return 0.05 if st else 0.10


def _factor(bar):
    """qfq/raw adjustment factor of a merged bar, else None."""
    raw, close = bar.get("raw_close"), bar.get("close")
    if raw and close and raw > 0:
        return close / raw
    return None


def _adj_price(bar, raw_price, entry_factor):
    """Continuous (ex-rights-adjusted) price of a raw price.

    Across a 10转10 split raw halves but the factor doubles, so
    raw * f_now / f_entry stays continuous instead of faking -50%.
    Without both factors the raw price is used as-is (raw-only feed
    limitation, stated in result)."""
    f = _factor(bar)
    if f and entry_factor:
        return raw_price * f / entry_factor
    return raw_price


def mark_price(bar, entry_factor=None):
    """Ex-rights-continuous mark for stop/equity/open-position.

    raw_close present: raw * f_now / f_entry. Only qfq close present:
    qfq / f_entry (qfq = raw * f_now, so this equals the same
    continuous price). Mixing qfq close with a raw entry price
    directly would fake a crash/gain across ex-dates."""
    raw = bar.get("raw_close")
    if raw:
        return _adj_price(bar, raw, entry_factor)
    close = bar.get("close")
    if close and entry_factor:
        return close / entry_factor
    return close


DEFAULT_COST_MODEL = {"commission_rate": 0.00025, "stamp_tax_rate": 0.0005,
                      "min_commission": 5.0, "min_commission_on": True}


def _fees(amount, side, cost_model):
    """(commission, stamp_tax) cash fees for a trade amount."""
    if not cost_model:
        return 0.0, 0.0
    commission = amount * float(cost_model.get("commission_rate") or 0)
    if cost_model.get("min_commission_on"):
        commission = max(commission,
                         float(cost_model.get("min_commission") or 0))
    stamp = (amount * float(cost_model.get("stamp_tax_rate") or 0)
             if side == "sell" else 0.0)
    return round(commission, 2), round(stamp, 2)


def _timing_pass(timing, day):
    """(allowed, reason). Missing timing data blocks new entries."""
    if not timing or timing.get("mode") in (None, "", "none"):
        return True, None
    series = timing.get("series") or {}
    value = series.get(day)
    if value is None:
        return False, "timing_data_missing"
    if timing["mode"] == "index_ma20":
        if isinstance(value, dict):
            close, ma20 = value.get("close"), value.get("ma20")
            if close is None or ma20 is None:
                return False, "timing_data_missing"
            allowed = close > ma20
        else:
            allowed = bool(value)
        return allowed, None if allowed else "index_below_ma20"
    if timing["mode"] == "sentiment":
        # Explicit None check: threshold=0 is a real setting and
        # must not be swallowed into the default 50 by `or`.
        raw_threshold = timing.get("threshold")
        threshold = (float(raw_threshold)
                     if raw_threshold is not None else 50.0)
        allowed = float(value) >= threshold
        return allowed, None if allowed \
            else "sentiment_below_threshold"
    return True, None


def _fetch(url, timeout=15):
    from .. import http_client
    return http_client.get_text(url, timeout=timeout, headers=HEADERS)


def tencent_volume_to_shares(symbol, volume):
    """Normalise Tencent daily-bar volume to shares (股).

    Measured 2026-12-03: STAR (688/689) bars already report
    shares (sh688146 Tencent 25489580 == Sina shares), every
    other board reports lots (手): sh600601 Tencent 5164552 手
    vs Sina 516455229 股. Judged on the 6-digit code only, so
    sh/sz/bj prefixes, Beijing 920/4/8 codes and index symbols
    (sh000001 etc.) all take the x100 leg; 688/689 keep as-is.
    Sina daily volume is already shares, so after this both
    legs share one unit."""
    code = str(symbol or "")[-6:]
    v = float(volume)
    return v if code.startswith(("688", "689")) else v * 100


def parse_tencent(text, symbol, adjusted=True):
    """Tencent kline payload -> bars. adjusted=True reads qfqday
    (indicator series, flagged adjusted); adjusted=False reads the
    raw day series and fills raw_* execution fields. Volume is
    normalised to shares (see tencent_volume_to_shares)."""
    from ..resilience import ContractValidator
    ContractValidator.validate_tencent_kline(text, symbol,
                                             adjusted=adjusted)
    data = json.loads(text)
    node = (data.get("data") or {}).get(symbol) or {}
    rows = node.get("qfqday") if adjusted else node.get("day")
    bars = []
    for r in rows or []:
        bar = {"date": r[0], "open": float(r[1]), "close": float(r[2]),
               "high": float(r[3]), "low": float(r[4]),
               "volume": tencent_volume_to_shares(symbol, r[5])}
        if adjusted:
            bar["adjusted"] = True
        else:
            bar.update(raw_open=bar["open"], raw_close=bar["close"],
                       raw_high=bar["high"], raw_low=bar["low"])
        bars.append(bar)
    return bars


def merge_raw_adjusted(adjusted_bars, raw_bars, raw_source=None):
    """Qfq bars for indicators + raw_* execution prices by date.
    Dates missing from the raw series keep no raw_* fields, so the
    engine records them unfilled instead of matching on qfq.
    raw_source names where the unadjusted leg came from (tencent /
    sina) so the price basis stays traceable per bar."""
    raw_by_date = {b["date"]: b for b in raw_bars or []}
    out = []
    for bar in adjusted_bars or []:
        merged = dict(bar)
        raw = raw_by_date.get(bar["date"])
        if raw:
            merged.update(raw_open=raw["open"], raw_close=raw["close"],
                          raw_high=raw["high"], raw_low=raw["low"])
            if raw_source:
                merged["raw_source"] = raw_source
        out.append(merged)
    return out


def parse_sina(text):
    """Sina daily K is unadjusted: it is both indicator and raw
    execution series."""
    bars = []
    for r in json.loads(text):
        bar = {"date": r["day"], "open": float(r["open"]),
               "close": float(r["close"]), "high": float(r["high"]),
               "low": float(r["low"]), "volume": float(r["volume"])}
        bar.update(raw_open=bar["open"], raw_close=bar["close"],
                   raw_high=bar["high"], raw_low=bar["low"])
        bars.append(bar)
    return bars


def _fetch_sina_daily(sym, count):
    text = _fetch("https://money.finance.sina.com.cn/quotes_service/api/"
                  "json_v2.php/CN_MarketData.getKLineData"
                  f"?symbol={sym}&scale=240&ma=no&datalen={count}")
    return parse_sina(text)


def fetch_daily(symbol, count=320):
    """Raw (unadjusted) series is fetched first-class for execution;
    qfq only drives indicators. If the Tencent raw leg fails (this
    environment sees intermittent HTTP 501 from that endpoint), the
    raw leg is backfilled from Sina unadjusted daily K merged by
    date; only when Sina also fails do bars stay adjusted-only
    (tencent_qfq_only, stated in the source) and never fill."""
    sym = normalize_symbol(symbol)
    from .. import resilience
    breaker = resilience.get_breaker("tencent_kline")
    if not breaker.allow():
        logger.warning("tencent kline breaker OPEN, sina fallback")
        return sym, _fetch_sina_daily(sym, count), "sina"
    try:
        qfq_text = _fetch(
            "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
            f"?param={sym},day,,,{count},qfq")
        adjusted = parse_tencent(qfq_text, sym, adjusted=True)
        if len(adjusted) >= 60:
            raw, raw_source = [], None
            try:
                raw_text = _fetch(
                    "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
                    f"?param={sym},day,,,{count},")
                raw = parse_tencent(raw_text, sym, adjusted=False)
                raw_source = "tencent" if raw else None
            except Exception:
                logger.warning("tencent raw kline failed; backfilling "
                               "raw leg from sina unadjusted daily K",
                               exc_info=True)
            if not raw:
                try:
                    raw = _fetch_sina_daily(sym, count)
                    raw_source = "sina" if raw else None
                except Exception:
                    logger.warning("sina raw backfill also failed; bars "
                                   "stay adjusted-only and will not fill",
                                   exc_info=True)
                    raw = []
            bars = merge_raw_adjusted(adjusted, raw, raw_source)
            if raw_source == "tencent":
                source = "tencent_raw+qfq"
            elif raw_source == "sina":
                source = "tencent_qfq+sina_raw"
            else:
                source = "tencent_qfq_only"
            breaker.record_success()
            return sym, bars, source
    except Exception as e:
        breaker.record_failure(e)
        logger.warning("tencent kline failed, falling back to sina", exc_info=True)
    return sym, _fetch_sina_daily(sym, count), "sina"


def _ma(values, i, n):
    if i + 1 < n:
        return None
    return sum(values[i - n + 1:i + 1]) / n


def _series(bars):
    """(closes, vols, highs) extracted once per run.

    _signal/_exit_signal used to rebuild these lists on every bar,
    making an 800-bar run O(n^2) in list construction and a
    20-symbol portfolio ~0.9s of pure overhead."""
    return ([b["close"] for b in bars],
            [b["volume"] for b in bars],
            [b["high"] for b in bars])


def _signal(strategy, bars, i, lim=0.10, series=None):
    closes, vols, highs = series if series is not None else _series(bars)
    c = closes[i]
    if strategy == "ma_breakout":
        ma20, ma20_prev = _ma(closes, i, 20), _ma(closes, i - 1, 20)
        return bool(ma20 and ma20_prev and closes[i - 1] <= ma20_prev
                    and c > ma20 and ma20 > ma20_prev)
    if strategy == "volume_breakout":
        if i < 20:
            return False
        prior_high = max(highs[i - 20:i])
        avg_vol = sum(vols[i - 20:i]) / 20
        return c > prior_high and avg_vol > 0 and vols[i] > 2 * avg_vol
    if strategy == "canslim_lite":
        if i < 150:
            return False
        ma50, ma150 = _ma(closes, i, 50), _ma(closes, i, 150)
        high120 = max(highs[i - 119:i + 1])
        avg_vol = sum(vols[i - 20:i]) / 20
        ret60 = c / closes[i - 60] - 1
        return bool(ma50 and ma150 and c > ma50 > ma150
                    and c >= 0.95 * high120 and ret60 > 0.15
                    and avg_vol > 0 and vols[i] > 1.4 * avg_vol)
    if strategy == "limit_up_next":
        if i < 1:
            return False
        # Raw ratio when the adjustment factor is unchanged (true
        # exchange pct); qfq ratio across an ex-date, where the raw
        # ratio would include the ex-rights gap.
        cur, prev = bars[i], bars[i - 1]
        if cur.get("raw_close") and prev.get("raw_close") and \
                _factor(cur) == _factor(prev):
            pct = cur["raw_close"] / prev["raw_close"] - 1
        else:
            pct = c / closes[i - 1] - 1
        return pct >= lim - 0.005
    raise ValueError(f"unknown strategy {strategy}")


def _exit_signal(strategy, bars, i, entry_price, held_days,
                 entry_factor=None, series=None):
    closes = series[0] if series is not None else _series(bars)[0]
    c = closes[i]
    # Hard stop on the ex-rights-continuous mark: a split halving
    # raw_close must not fake a -50% crash / stop-out.
    mark = mark_price(bars[i], entry_factor)
    if mark <= entry_price * 0.92:  # hard stop -8%
        return True
    if strategy in ("ma_breakout", "volume_breakout"):
        ma10 = _ma(closes, i, 10)
        return bool(ma10 and c < ma10)
    if strategy == "canslim_lite":
        ma20 = _ma(closes, i, 20)
        return bool(ma20 and c < ma20) or mark <= entry_price * 0.93
    if strategy == "limit_up_next":
        return held_days >= 5 or mark <= entry_price * 0.95
    return False


def run_backtest(bars, strategy, capital=100000.0, symbol="",
                 gap_limit=None, cost=COST, slippage=0.0,
                 lot_size=100, st=False, cost_model=None, timing=None):
    if strategy not in STRATEGIES:
        raise ValueError(f"unknown strategy {strategy}")
    if len(bars) < 60:
        raise ValueError("not enough bars")
    def lim_at(bar):
        # Historical rule for that bar's date; per-bar ST flag wins.
        return limit_ratio(symbol, bar.get("date", ""),
                           st=bool(bar.get("st", st))) if symbol else 0.10
    lim = lim_at(bars[-1])
    # Strategy-specific gap cap: 涨停次日不高开追买 means a real cap
    # (default +3%), not merely "not quite limit-up".
    if gap_limit is None:
        gap_limit = 0.03 if strategy == "limit_up_next" else lim
    cash, shares, entry = capital, 0.0, None
    arrays = _series(bars)
    pending = None  # {side, signal_date, order}
    trades, equity, signals, orders = [], [], [], []
    realised_cash = capital
    timing_blocked = []

    def exec_price(bar, side):
        # Execution only on unadjusted prices. Adjusted-only bars
        # (adjusted=True without raw_open) never fill; plain bars
        # without the flag are treated as raw (synthetic/legacy).
        raw = bar.get("raw_open")
        if raw is None:
            if bar.get("adjusted"):
                return None
            raw = bar["open"]
        if cost_model:
            # Real asymmetric costs are cash fees (see _fees);
            # only slippage moves the execution price.
            return raw * (1 + slippage) if side == "buy" \
                else raw * (1 - slippage)
        adj = cost + slippage
        return raw * (1 + adj) if side == "buy" else raw * (1 - adj)

    def suspended(bar):
        return bool(bar.get("suspended")) or not bar.get("volume")

    for i, bar in enumerate(bars):
        lim = lim_at(bar)
        # Gap/limit checks on raw prices when available (qfq ratios
        # distort across ex-dates); fall back to series ratios only
        # for plain raw bars.
        if i and bar.get("raw_open") is not None and \
                bars[i - 1].get("raw_close") is not None and \
                _factor(bar) == _factor(bars[i - 1]):
            open_pct = bar["raw_open"] / bars[i - 1]["raw_close"] - 1
        else:
            prev_close = bars[i - 1]["close"] if i else bar["open"]
            open_pct = bar["open"] / prev_close - 1 if prev_close else 0
        if pending:
            side, order = pending["side"], pending["order"]
            reason = None
            if exec_price(bar, side) is None:
                reason = "missing_raw_open"
            elif suspended(bar):
                reason = "suspended"
            elif side == "buy" and open_pct >= lim - 0.002:
                reason = "limit_up_open"
            elif side == "buy" and open_pct > gap_limit:
                reason = "gap_limit"
            elif side == "sell" and open_pct <= -(lim - 0.002):
                reason = "limit_down_open"
            if reason:
                order["attempts"].append(
                    {"date": bar["date"], "reason": reason})
                if side == "buy":
                    order["status"] = "unfilled"
                    order["reason"] = reason
                    pending = None
                # sell stays pending (deferred), reason recorded
            elif side == "buy" and not shares:
                price = exec_price(bar, "buy")
                qty = cash / price
                if lot_size:
                    qty = int(qty // lot_size) * lot_size
                # Cash fees must also be affordable.
                while qty > 0:
                    commission, _ = _fees(qty * price, "buy", cost_model)
                    if qty * price + commission <= cash + 1e-9:
                        break
                    qty -= lot_size or 1
                if qty <= 0:
                    order.update(status="unfilled",
                                 reason="insufficient_cash_for_lot")
                else:
                    commission, _ = _fees(qty * price, "buy", cost_model)
                    shares = float(qty)
                    cash -= qty * price + commission
                    entry = {"date": bar["date"], "price": round(price, 3),
                             "index": i, "shares": shares,
                             "factor": _factor(bar),
                             "entry_fees": commission,
                             "entry_amount": round(qty * price, 2)}
                    order.update(status="filled", fill_date=bar["date"],
                                 fill_price=round(price, 3),
                                 fees=commission)
                pending = None
            elif side == "sell" and shares:
                # Continuous pricing: split/dividend-adjusted sell
                # price so proceeds include the expanded share count.
                price = _adj_price(bar, exec_price(bar, "sell"),
                                   (entry or {}).get("factor"))
                gross = shares * price
                commission, stamp = _fees(gross, "sell", cost_model)
                proceeds = gross - commission - stamp
                cash += proceeds
                realised_cash = cash
                entry_total = (entry.get("entry_amount")
                               or shares * entry["price"]) \
                    + (entry.get("entry_fees") or 0)
                trades.append({
                    **entry, "exit_date": bar["date"],
                    "exit_price": round(price, 3),
                    "gross_return_pct": round(
                        (price / entry["price"] - 1) * 100, 2),
                    "exit_fees": commission + stamp,
                    "commission": commission, "stamp_tax": stamp,
                    "return_pct": round(
                        (proceeds / entry_total - 1) * 100, 2)})
                order.update(status="filled", fill_date=bar["date"],
                             fill_price=round(price, 3),
                             fees=commission + stamp)
                shares, entry, pending = 0.0, None, None
        mark = mark_price(bar, (entry or {}).get("factor"))
        equity.append({"date": bar["date"],
                       "equity": round(cash + shares * mark, 2)})
        if i == len(bars) - 1:
            break
        if shares and not pending and entry["index"] < i:  # T+1
            if _exit_signal(strategy, bars, i, entry["price"],
                            i - entry["index"],
                            entry_factor=entry.get("factor"),
                            series=arrays):
                order = {"side": "sell", "signal_date": bar["date"],
                         "status": "pending", "attempts": []}
                orders.append(order)
                signals.append({"date": bar["date"], "side": "sell"})
                pending = {"side": "sell", "order": order}
        elif not shares and not pending and _signal(
                strategy, bars, i, lim, series=arrays):
            allowed, why = _timing_pass(timing, bar["date"])
            if not allowed:
                timing_blocked.append({"date": bar["date"],
                                       "reason": why})
            else:
                order = {"side": "buy", "signal_date": bar["date"],
                         "status": "pending", "attempts": []}
                orders.append(order)
                signals.append({"date": bar["date"], "side": "buy"})
                pending = {"side": "buy", "order": order}
    if pending and pending["order"]["status"] == "pending":
        pending["order"]["status"] = "unfilled"
        pending["order"]["reason"] = (
            pending["order"]["attempts"][-1]["reason"]
            if pending["order"]["attempts"] else "end_of_data")
    open_position = None
    if shares:
        mark = mark_price(bars[-1], (entry or {}).get("factor"))
        open_position = {
            **entry, "mark_date": bars[-1]["date"],
            "mark_price": round(mark, 3),
            "market_value": round(shares * mark, 2),
            "unrealized_pct": round((mark / entry["price"] - 1) * 100, 2),
            "note": "末日未平仓，仅按收盘估值，不计已实现收益/成交/胜率",
        }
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
        "realized_return_pct": round(
            (realised_cash / capital - 1) * 100, 2) if not shares else None,
        "max_drawdown_pct": round(max_dd * 100, 2),
        "sharpe": round(sharpe, 2),
        "final_equity": values[-1],
        "open_position": open_position,
        "signals": signals[-50:],
        "orders": orders[-50:],
        "params": {"gap_limit": gap_limit, "cost": cost,
                   "slippage": slippage, "lot_size": lot_size,
                   "limit_ratio": lim, "st": st,
                   "cost_model": cost_model,
                   "timing": ({"mode": timing.get("mode"),
                               "threshold": timing.get("threshold")}
                              if timing else None)},
        "timing_blocked": timing_blocked[-50:],
        "timing_blocked_count": len(timing_blocked),
        "total_fees": round(sum(
            (t.get("entry_fees") or 0) + (t.get("exit_fees") or 0)
            for t in trades), 2),
        "data_limitations": ("指标用前复权价、成交只用未复权原始价；"
                             "腾讯日K成交量已归一为股（688/689原为股、"
                             "其余手×100，与新浪股口径一致）；"
                             "缺原始开盘价记未成交不回退复权序列；"
                             "涨跌幅规则按历史日期匹配（创业板2020-08-24前10%、"
                             "北交所2021-11-15前10%）；历史停牌/ST/上市阶段"
                             "以bar标记与参数为准，数据源未提供时无法核实。"
                             "现金分红以除权连续价近似计入总收益，"
                             "未显式记现金分红到账、未扣分红税。"
                             "样本仅含传入标的的历史K线，退市/长期停牌股"
                             "不在样本内，存在幸存者偏差，不代表全市场。"),
        "equity_curve": equity,
        "trade_list": trades[-50:],
        "disclaimer": "回测不代表未来收益；末日未平仓仅估值不算成交；"
                      "涨跌停/停牌无法成交已按规则模拟；本工具不自动下单。",
    }


def run_portfolio(bars_by_symbol, strategy, capital=100000.0,
                  max_positions=3, max_position_pct=0.4,
                  cost_model=None, timing=None, slippage=0.0,
                  lot_size=100, gap_limit=None):
    """Multi-stock portfolio backtest, same signal/execution rules.

    Signals at close t execute at the symbol's next bar open;
    T+1, limit/suspension/missing-raw unfilled rules, ex-rights
    continuous marks and asymmetric cash fees all apply. Timing
    gates new entries only (never forces exits); missing timing
    data blocks entries and is counted.
    """
    if strategy not in STRATEGIES:
        raise ValueError(f"unknown strategy {strategy}")
    series = {}
    for symbol, bars in (bars_by_symbol or {}).items():
        if len(bars or []) >= 60:
            series[symbol] = sorted(bars, key=lambda b: b["date"])
    if not series:
        raise ValueError("not enough bars")
    dates = sorted({b["date"] for bars in series.values() for b in bars})
    index = {sym: {b["date"]: i for i, b in enumerate(bars)}
             for sym, bars in series.items()}
    arrays_by_symbol = {sym: _series(bars)
                        for sym, bars in series.items()}
    cash = float(capital)
    positions = {}   # symbol -> entry dict
    pending = {}     # symbol -> {side, order, signal_date}
    trades, orders, equity, timing_blocked = [], [], [], []
    last_mark = {}

    def raw_open(bar):
        if bar.get("raw_open") is not None:
            return bar["raw_open"]
        return None if bar.get("adjusted") else bar.get("open")

    for day in dates:
        # Execute pending orders on today's bar for that symbol.
        # Sells first: they free cash and position slots for buys
        # signalling the same day; insertion order must not decide
        # whether a buy fills (max_positions / cash checks).
        for symbol in sorted(
                list(pending),
                key=lambda s: 0 if pending[s]["side"] == "sell" else 1):
            i = index[symbol].get(day)
            if i is None:
                continue
            bar, bars = series[symbol][i], series[symbol]
            pend = pending[symbol]
            if pend["signal_date"] >= day:
                continue
            side, order = pend["side"], pend["order"]
            lim = limit_ratio(symbol, day, st=bool(bar.get("st")))
            gap = gap_limit if gap_limit is not None else (
                0.03 if strategy == "limit_up_next" else lim)
            if i and bar.get("raw_open") is not None and \
                    bars[i - 1].get("raw_close") is not None and \
                    _factor(bar) == _factor(bars[i - 1]):
                open_pct = bar["raw_open"] / bars[i - 1]["raw_close"] - 1
            elif i and bars[i - 1].get("close"):
                open_pct = bar["open"] / bars[i - 1]["close"] - 1
            else:
                open_pct = 0.0
            reason = None
            if raw_open(bar) is None:
                reason = "missing_raw_open"
            elif bar.get("suspended") or not bar.get("volume"):
                reason = "suspended"
            elif side == "buy" and open_pct >= lim - 0.002:
                reason = "limit_up_open"
            elif side == "buy" and open_pct > gap:
                reason = "gap_limit"
            elif side == "sell" and open_pct <= -(lim - 0.002):
                reason = "limit_down_open"
            if reason:
                order["attempts"].append({"date": day, "reason": reason})
                if side == "buy":
                    order.update(status="unfilled", reason=reason)
                    del pending[symbol]
                continue
            if side == "buy":
                if symbol in positions or \
                        len(positions) >= max_positions:
                    order.update(status="unfilled",
                                 reason="max_positions")
                    del pending[symbol]
                    continue
                price = raw_open(bar) * (1 + slippage)
                budget = min(cash, capital * max_position_pct)
                qty = int((budget / price) // lot_size) * lot_size \
                    if lot_size else budget / price
                while qty > 0:
                    commission, _ = _fees(qty * price, "buy", cost_model)
                    if qty * price + commission <= budget + 1e-9:
                        break
                    qty -= lot_size or 1
                if qty <= 0:
                    order.update(status="unfilled",
                                 reason="insufficient_cash_for_lot")
                else:
                    commission, _ = _fees(qty * price, "buy", cost_model)
                    cash -= qty * price + commission
                    positions[symbol] = {
                        "symbol": symbol, "date": day,
                        "price": round(price, 3), "index": i,
                        "shares": float(qty), "factor": _factor(bar),
                        "entry_fees": commission,
                        "entry_amount": round(qty * price, 2)}
                    order.update(status="filled", fill_date=day,
                                 fill_price=round(price, 3),
                                 fees=commission)
                del pending[symbol]
            else:
                entry = positions.get(symbol)
                if not entry:
                    del pending[symbol]
                    continue
                price = _adj_price(
                    bar, raw_open(bar) * (1 - slippage),
                    entry.get("factor"))
                gross = entry["shares"] * price
                commission, stamp = _fees(gross, "sell", cost_model)
                proceeds = gross - commission - stamp
                cash += proceeds
                entry_total = entry["entry_amount"] + entry["entry_fees"]
                trades.append({
                    **entry, "exit_date": day,
                    "exit_price": round(price, 3),
                    "gross_return_pct": round(
                        (price / entry["price"] - 1) * 100, 2),
                    "exit_fees": commission + stamp,
                    "commission": commission, "stamp_tax": stamp,
                    "return_pct": round(
                        (proceeds / entry_total - 1) * 100, 2)})
                order.update(status="filled", fill_date=day,
                             fill_price=round(price, 3),
                             fees=commission + stamp)
                del positions[symbol]
                del pending[symbol]
        # Mark to market.
        holdings_value = 0.0
        for symbol, entry in positions.items():
            i = index[symbol].get(day)
            if i is not None:
                last_mark[symbol] = mark_price(
                    series[symbol][i], entry.get("factor"))
            holdings_value += entry["shares"] * (
                last_mark.get(symbol) or entry["price"])
        total = cash + holdings_value
        equity.append({"date": day, "equity": round(total, 2),
                       "cash": round(cash, 2),
                       "cash_ratio_pct": round(
                           cash / total * 100, 1) if total else None,
                       "positions": len(positions)})
        # Signals at today's close.
        for symbol, bars in series.items():
            i = index[symbol].get(day)
            if i is None or i == len(bars) - 1 or symbol in pending:
                continue
            lim = limit_ratio(symbol, day, st=bool(bars[i].get("st")))
            if symbol in positions:
                entry = positions[symbol]
                if entry["index"] < i and _exit_signal(
                        strategy, bars, i, entry["price"],
                        i - entry["index"],
                        entry_factor=entry.get("factor"),
                        series=arrays_by_symbol[symbol]):
                    order = {"symbol": symbol, "side": "sell",
                             "signal_date": day, "status": "pending",
                             "attempts": []}
                    orders.append(order)
                    pending[symbol] = {"side": "sell", "order": order,
                                       "signal_date": day}
            elif _signal(strategy, bars, i, lim,
                         series=arrays_by_symbol[symbol]):
                allowed, why = _timing_pass(timing, day)
                if not allowed:
                    timing_blocked.append({"date": day, "symbol": symbol,
                                           "reason": why})
                    continue
                order = {"symbol": symbol, "side": "buy",
                         "signal_date": day, "status": "pending",
                         "attempts": []}
                orders.append(order)
                pending[symbol] = {"side": "buy", "order": order,
                                   "signal_date": day}
    for pend in pending.values():
        if pend["order"]["status"] == "pending":
            pend["order"]["status"] = "unfilled"
            pend["order"]["reason"] = (
                pend["order"]["attempts"][-1]["reason"]
                if pend["order"]["attempts"] else "end_of_data")
    values = [e["equity"] for e in equity]
    peak, max_dd = values[0], 0.0
    for v in values:
        peak = max(peak, v)
        max_dd = min(max_dd, v / peak - 1)
    wins = sum(1 for t in trades if t["return_pct"] > 0)
    return {
        "strategy": strategy, "strategy_label": STRATEGIES[strategy],
        "symbols": sorted(series), "bars": len(dates),
        "start": dates[0], "end": dates[-1],
        "trades": len(trades),
        "win_rate": round(wins / len(trades) * 100, 1) if trades else 0.0,
        "total_return_pct": round((values[-1] / capital - 1) * 100, 2),
        "max_drawdown_pct": round(max_dd * 100, 2),
        "final_equity": values[-1], "cash": round(cash, 2),
        "avg_cash_ratio_pct": round(statistics.mean(
            [e["cash_ratio_pct"] for e in equity
             if e["cash_ratio_pct"] is not None]), 1),
        "open_positions": [
            {**e, "mark_price": round(
                last_mark.get(sym) or e["price"], 3),
             "note": "末日未平仓，仅估值不计成交/胜率"}
            for sym, e in positions.items()],
        "orders": orders[-100:], "trade_list": trades[-100:],
        "timing_blocked": timing_blocked[-50:],
        "timing_blocked_count": len(timing_blocked),
        "total_fees": round(sum(
            (t.get("entry_fees") or 0) + (t.get("exit_fees") or 0)
            for t in trades), 2),
        "params": {"max_positions": max_positions,
                   "max_position_pct": max_position_pct,
                   "cost_model": cost_model, "slippage": slippage,
                   "timing": ({"mode": timing.get("mode"),
                               "threshold": timing.get("threshold")}
                              if timing else None)},
        "equity_curve": equity,
        "data_limitations": "信号收盘确认、次日开盘成交；T+1/涨跌停/"
                            "停牌/缺原始价记未成交；除权连续价估值，"
                            "现金分红近似计入未扣分红税；择时只闸新开仓；"
                            "样本仅含传入标的，退市股不在内，"
                            "存在幸存者偏差",
        "disclaimer": "回测不代表未来收益；末日未平仓仅估值；不自动下单。",
    }
