"""Full-trading-day intraday acceptance summary.

Reads collector_rounds (one row per 15s market-collection attempt,
written by the collector) and summarises a day: round completeness
vs the expected 15s slots, quote lag (collected_at - quote_time)
p50/p95/max, round duration p50/p95, paginated-fallback count,
rejected/failed rounds, lunch-break resume (first ok round at/after
13:00 and its delay), morning/afternoon last rounds and the final
close round (last ok round, incl. the 15:00-15:02 grace capture).

This module only summarises recorded rounds; it never claims a day
was run. A date with no rounds is insufficient_data.
"""
import hashlib
import json
import math
from datetime import datetime
from zoneinfo import ZoneInfo

from .. import config, database
from . import trading_calendar

TZ = ZoneInfo("Asia/Shanghai")
# 09:30-11:30 + 13:00-15:00 = 240 minutes of trading windows.
TRADING_MINUTES = 240


def _parse(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace(" ", "T")[:19])
    except ValueError:
        return None
    return dt.replace(tzinfo=TZ) if dt.tzinfo is None else dt


def _percentile(values, pct):
    vals = sorted(v for v in values if v is not None)
    if not vals:
        return None
    idx = min(len(vals) - 1,
              max(0, int(round(pct / 100 * (len(vals) - 1)))))
    return round(float(vals[idx]), 3)


def expected_rounds(interval_secs=None):
    interval = int(interval_secs or config.MARKET_INTERVAL or 15)
    # 上午、下午各 120 分钟分别向上取整：7 分钟间隔每段
    # ceil(7200/420)=18 槽、全天 36 槽，不能先合并再截断成 34。
    per_session = math.ceil((TRADING_MINUTES // 2) * 60
                            / max(1, interval))
    return per_session * 2


def summarize(date, rounds=None, interval_secs=None):
    date = str(date)[:10]
    if rounds is None:
        rounds = database.list_collector_rounds(date)
    rounds = sorted(rounds or [],
                    key=lambda r: (str(r.get("started_at") or ""),
                                   r.get("id") or 0))
    expected = expected_rounds(interval_secs)
    ok_rounds = [r for r in rounds if r.get("ok")]
    failed = [r for r in rounds if not r.get("ok")]
    fallbacks = [r for r in rounds
                 if r.get("source_path") == "paginated_fallback"]
    lags = [r.get("quote_lag_secs") for r in ok_rounds]
    durations = [r.get("duration_ms") for r in rounds]

    def _at(hour, minute):
        return datetime.fromisoformat(
            f"{date}T{hour:02d}:{minute:02d}:00").replace(tzinfo=TZ)

    def _first_ok_at_or_after(moment):
        for r in ok_rounds:
            started = _parse(r.get("started_at"))
            if started and started >= moment:
                return r, round((started - moment).total_seconds(), 1)
        return None, None

    def _last_ok_before(moment):
        found = None
        for r in ok_rounds:
            started = _parse(r.get("started_at"))
            if started and started <= moment:
                found = r
        return found

    lunch_resume, lunch_delay = _first_ok_at_or_after(_at(13, 0))
    morning_last = _last_ok_before(_at(11, 32))
    close_last = ok_rounds[-1] if ok_rounds else None
    # Gaps between consecutive ok rounds inside trading windows
    # (lunch gap excluded by only counting same-session pairs).
    gaps = []
    ok_times = [(_parse(r.get("started_at")), r) for r in ok_rounds]
    ok_times = [(t, r) for t, r in ok_times if t]
    for (t1, _), (t2, _) in zip(ok_times, ok_times[1:]):
        same_session = (t1.hour < 12) == (t2.hour < 12)
        if same_session:
            gaps.append((t2 - t1).total_seconds())
    # 完整度按交易时段内的成功时槽去重：同一时槽重复成功、
    # 时段外轮次都不多算。收盘确认看源报价时间是否已到当日
    # 15:00，15:00后请求到收盘前旧价不算取得收盘报价。
    interval = int(interval_secs or config.MARKET_INTERVAL or 15)
    covered_slots = set()
    for r in ok_rounds:
        started = _parse(r.get("started_at"))
        if not started or started.date().isoformat() != date:
            continue
        seconds = (started.hour * 3600 + started.minute * 60
                   + started.second)
        for session, (start_s, end_s) in enumerate(
                ((9 * 3600 + 1800, 11 * 3600 + 1800),
                 (13 * 3600, 15 * 3600))):
            offset = seconds - start_s
            if 0 <= offset < end_s - start_s:
                covered_slots.add(
                    (session, int(offset // max(1, interval))))
    completeness_raw = (min(1.0, len(covered_slots) / expected)
                        if expected else None)
    completeness = (round(completeness_raw, 4)
                    if completeness_raw is not None else None)
    close_quote_times = []
    for r in ok_rounds:
        qt = _parse(r.get("quote_time"))
        # 实际观测时刻（完成/采集/开始，交易所时区）也须已到
        # 15:00：源时钟快几秒、收盘前就报 15:00 的报价，是
        # 尚未观测到的收盘，不能确认完整日。
        observed = (_parse(r.get("finished_at"))
                    or _parse(r.get("collected_at"))
                    or _parse(r.get("started_at")))
        if (qt and observed
                and qt.date().isoformat() == date and qt >= _at(15, 0)
                and observed.date().isoformat() == date
                and observed >= _at(15, 0)):
            close_quote_times.append(qt)
    close_confirmed = bool(close_quote_times)
    # Resilience audit derived from recorded rounds: circuit-open
    # rejections, fallback use, failure streaks and fail->ok
    # self-healing recoveries (with time to recover).
    circuit_open = [r for r in rounds
                    if "circuit OPEN" in str(r.get("error") or "")
                    or "circuit_open" in str(
                        r.get("fallback_reason") or "")]
    streak = longest_streak = 0
    recoveries = []
    fail_since = None
    for r in rounds:
        if r.get("ok"):
            if fail_since is not None:
                started = _parse(r.get("started_at"))
                recoveries.append({
                    "recovered_at": r.get("started_at"),
                    "downtime_secs": (
                        round((started - fail_since).total_seconds(), 1)
                        if started and fail_since else None),
                    "failed_rounds": streak})
                fail_since = None
            streak = 0
        else:
            if fail_since is None:
                fail_since = _parse(r.get("started_at"))
            streak += 1
            longest_streak = max(longest_streak, streak)
    resilience = {
        "circuit_open_rounds": len(circuit_open),
        "fallback_rounds": len(fallbacks),
        "longest_failure_streak": longest_streak,
        "recovery_count": len(recoveries),
        "recoveries": recoveries[:20],
        "unrecovered_at_day_end": fail_since is not None,
        "note": "由落库轮次推导：熔断拒绝/分页回退/失败连串/"
                "失败后恢复；无故障日恢复次数为0不代表未验证熔断逻辑",
    }
    is_session = trading_calendar.is_trading_day(date)
    return {
        "date": date,
        "is_trading_day": bool(is_session),
        "status": "ok" if rounds else "insufficient_data",
        "interval_secs": int(interval_secs
                             or config.MARKET_INTERVAL or 15),
        "expected_rounds": expected,
        "rounds_attempted": len(rounds),
        "rounds_ok": len(ok_rounds),
        "rounds_failed": len(failed),
        "success_rate": (round(len(ok_rounds) / len(rounds), 4)
                         if rounds else None),
        "completeness_rate": completeness,
        "covered_slots": len(covered_slots),
        "close_confirmed": close_confirmed,
        "close_quote_time": (
            max(close_quote_times).isoformat(timespec="seconds")
            if close_quote_times else None),
        "paginated_fallback_count": len(fallbacks),
        "fallback_reasons": sorted({
            r.get("fallback_reason") for r in fallbacks
            if r.get("fallback_reason")}),
        "quote_lag_secs": {
            "p50": _percentile(lags, 50),
            "p95": _percentile(lags, 95),
            "max": (round(max(v for v in lags if v is not None), 3)
                    if any(v is not None for v in lags) else None),
            "samples": sum(1 for v in lags if v is not None),
        },
        "duration_ms": {
            "p50": _percentile(durations, 50),
            "p95": _percentile(durations, 95),
            "max": (max(v for v in durations if v is not None)
                    if any(v is not None for v in durations)
                    else None),
        },
        "max_gap_secs_same_session": (
            round(max(gaps), 1) if gaps else None),
        "gaps_over_60s": sum(1 for g in gaps if g > 60),
        "lunch_resume": {
            "first_ok_at": (lunch_resume or {}).get("started_at"),
            "delay_secs_after_1300": lunch_delay,
        },
        "morning_last_round": (
            {k: morning_last.get(k) for k in
             ("started_at", "quote_time", "source_path")}
            if morning_last else None),
        "close_last_round": (
            {k: close_last.get(k) for k in
             ("started_at", "finished_at", "quote_time",
              "collected_at", "source_path", "received",
              "expected")}
            if close_last else None),
        "resilience": resilience,
        "sample_progress": sample_progress(),
        "verdict": (
            "insufficient_data" if not rounds else
            "complete_day" if is_session
            and completeness_raw is not None
            and completeness_raw >= 0.95 and close_confirmed else
            "partial_day"),
        "errors": [r.get("error") for r in failed
                   if r.get("error")][:20],
        "method": (
            "expected_rounds = ceil(120 trading minutes / poll "
            "interval) x 2 sessions; "
            "completeness = distinct successful in-session slots / "
            "expected (capped at 1); complete_day also requires a "
            "same-day source quote_time at/after 15:00 actually "
            "observed at/after 15:00 (Asia/Shanghai); verdict "
            "uses the unrounded completeness ratio; "
            "quote_lag = collected_at - quote_time of the validated "
            "snapshot; fallback = batch path failed/rejected and "
            "paginated listing used; lunch_resume = first ok round "
            "started at/after 13:00; close_last_round = last ok "
            "round of the day (15:00-15:02 grace capture included). "
            "No rounds recorded -> insufficient_data; this summary "
            "never claims a day ran without recorded rounds."),
    }


def persist_daily_report(date, now=None):
    """Summarise and persist the day's acceptance report.

    Idempotent per date (upsert). A day with no recorded rounds is
    still persisted as insufficient_data so the gap is explicit,
    never dressed up as a completed acceptance run."""
    now = now or datetime.now(TZ)
    payload = summarize(date)
    digest = hashlib.sha256(json.dumps(
        payload, ensure_ascii=False, sort_keys=True,
        default=str).encode("utf-8")).hexdigest()
    generated_at = now.isoformat(timespec="seconds")
    database.save_acceptance_report(
        date, generated_at, payload, digest)
    return {"date": str(date)[:10], "generated_at": generated_at,
            "content_hash": digest, "payload": payload}


def sample_progress(target_days=20):
    """20+ trading-day accumulation progress; no weight tuning
    is advised before the target is reached."""
    counts = database.sample_progress()
    # 两表同日都有才算积累一天；各存一天但日期不同不算。
    days = counts.get("overlap_days", 0)
    return {**counts, "target_days": target_days,
            "accumulated_days": days,
            "remaining_days": max(0, target_days - days),
            "ready_for_weight_review": days >= target_days,
            "note": ("样本未满20个交易日，不调权；此数只说明"
                     "榜单与情绪档案同日齐全，不说明收益已成熟"
                     if days < target_days else
                     "样本已满20个交易日，可复核调权（仍须看超额与覆盖）")}
