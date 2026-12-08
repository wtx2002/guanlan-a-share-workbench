"""Risk-factor provider: 质押 / 解禁 / 研发资本化.

质押/解禁 use Eastmoney datacenter tables already used by the
event calendar (RPT_CSDC_LIST / RPT_LIFT_STAGE, per-stock
filter), no key needed, 24h cache, serial >=1s-spaced requests.
研发资本化 still needs the optional Tushare token; without it
that one factor stays labelled 无数据. Guardrail thresholds and
scoring weights are unchanged by the source switch.

Never fabricate: any missing field / API error / unconfigured
token yields None for that factor with the reason attached.
Methodology notes (stated, not hidden):
- pledge_ratio: latest RPT_CSDC_LIST PLEDGE_RATIO, the
  company-wide pledged share, NOT the controlling
  shareholder's pledge ratio; the check detail says so.
- unlock_30d_ratio: sum of RPT_LIFT_STAGE TOTAL_RATIO (share
  of total capital) for free dates within the next 30 days;
  FREE_RATIO (share of float shares) is carried separately.
  An empty result (code 9201) is a real "no unlock in 30d".
- rd_capitalization_ratio: balancesheet.dev_exp /
  (dev_exp + income.rd_exp) for the latest aligned period,
  only when both fields exist; otherwise None.
"""
import json
import threading
import time
from datetime import date, timedelta
from typing import Optional, Protocol

from .. import config

CACHE_TTL = 24 * 3600
TUSHARE_URL = "https://api.tushare.pro"


class RiskFactorProvider(Protocol):
    name: str

    def is_configured(self) -> bool: ...

    def fetch_pledge_ratio(self, symbol: str) -> Optional[dict]: ...

    def fetch_unlock_schedule(self, symbol: str) -> Optional[list]: ...

    def fetch_rd_capitalization(self, symbol: str) -> Optional[dict]: ...


def _empty(reason):
    return {"pledge_ratio": None, "pledge_as_of": None,
            "unlock_30d_ratio": None, "unlock_30d_free_ratio": None,
            "unlock_events": [],
            "rd_capitalization_ratio": None, "rd_as_of": None,
            "source": None, "available": False, "reason": reason}


class NullRiskFactorProvider:
    """No token: silent skip, 无数据降级锁 (never an error)."""
    name = "null"

    def is_configured(self):
        return False

    def fetch_pledge_ratio(self, symbol):
        return None

    def fetch_unlock_schedule(self, symbol):
        return None

    def fetch_rd_capitalization(self, symbol):
        return None

    def get_risk_factors(self, code):
        return _empty("GUANLAN_TUSHARE_TOKEN未配置，未接入数据源")


class _RateLimiter:
    """Min-interval limiter (QPS), thread-safe, clock injectable."""

    def __init__(self, qps, clock=time.monotonic, sleep=time.sleep):
        self.min_interval = 1.0 / qps if qps and qps > 0 else 0.0
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()
        self._last = None

    def wait(self):
        if not self.min_interval:
            return
        with self._lock:
            now = self._clock()
            if self._last is not None:
                delay = self.min_interval - (now - self._last)
                if delay > 0:
                    self._sleep(delay)
                    now = self._clock()
            self._last = now


def _ts_code(code):
    """600519 / sh600519 / 600519.SH -> Tushare ts_code.
    Beijing 920xxx checked before the generic 9->SH rule."""
    s = str(code or "").strip().upper()
    if "." in s and len(s.split(".")[0]) == 6:
        return s
    if s[:2] in ("SH", "SZ", "BJ") and len(s) == 8:
        return f"{s[2:]}.{s[:2]}"
    code = "".join(c for c in s if c.isdigit())[-6:]
    if code.startswith(("920", "4", "8")):
        return f"{code}.BJ"
    if code.startswith(("6", "9")):
        return f"{code}.SH"
    return f"{code}.SZ"


class TushareAPIError(RuntimeError):
    """code carries the HTTP-like class (401 auth / 429 rate
    limit) so resilience.classify_error and the breaker treat
    rate limiting as immediate-open, per policy."""

    def __init__(self, code, msg):
        super().__init__(f"tushare error {code}: {msg}")
        self.code = code


class TushareRiskFactorProvider:
    name = "tushare"

    def __init__(self, token, qps=2.0, timeout=15.0, fetcher=None,
                 today=None):
        self._token = token or ""
        self._timeout = timeout
        self._limiter = _RateLimiter(qps)
        # fetcher(api_name, params, fields) -> list[dict]; tests
        # inject fixtures, default hits api.tushare.pro.
        self._fetcher = fetcher
        self._today = today  # callable -> date, for tests
        self._cache = {}
        self._cache_lock = threading.Lock()

    def is_configured(self):
        return bool(self._token)

    def _call(self, api_name, params, fields):
        if self._fetcher is not None:
            return self._fetcher(api_name, params, fields)
        from .. import http_client
        self._limiter.wait()
        body = json.dumps({
            "api_name": api_name, "token": self._token,
            "params": params, "fields": fields}).encode()
        text = http_client.request_text(
            "POST", TUSHARE_URL, timeout=self._timeout,
            headers={"Content-Type": "application/json"}, data=body)
        payload = json.loads(text)
        if payload.get("code") not in (0, None):
            raw_code = payload.get("code")
            msg = str(payload.get("msg") or "")
            if raw_code in (40101, 40102) or "token" in msg.lower():
                raise TushareAPIError(401, msg)
            if raw_code == 40203 or "每分钟最多访问" in msg \
                    or "限流" in msg:
                raise TushareAPIError(429, msg)
            raise TushareAPIError(
                raw_code if isinstance(raw_code, int)
                and 100 <= raw_code <= 599 else 502, msg)
        data = payload.get("data") or {}
        cols = data.get("fields") or []
        return [dict(zip(cols, row)) for row in data.get("items") or []]

    def fetch_pledge_ratio(self, symbol):
        rows = self._call(
            "pledge_stat", {"ts_code": _ts_code(symbol)},
            "ts_code,end_date,pledge_count,pledge_ratio")
        rows = [r for r in rows if r.get("pledge_ratio") is not None]
        if not rows:
            return None
        latest = max(rows, key=lambda r: str(r.get("end_date") or ""))
        return {"pledge_ratio": float(latest["pledge_ratio"]),
                "as_of": str(latest.get("end_date") or "")}

    def fetch_unlock_schedule(self, symbol):
        today = (self._today() if self._today else date.today())
        rows = self._call(
            "share_float",
            {"ts_code": _ts_code(symbol),
             "start_date": today.strftime("%Y%m%d"),
             "end_date": (today + timedelta(days=30)).strftime("%Y%m%d")},
            "ts_code,ann_date,float_date,float_share,float_ratio,"
            "holder_name,share_type")
        events = []
        for r in rows:
            if r.get("float_ratio") is None:
                continue
            events.append({
                "float_date": str(r.get("float_date") or ""),
                "float_ratio": float(r["float_ratio"]),
                "holder_name": r.get("holder_name") or "",
                "share_type": r.get("share_type") or ""})
        return events

    def fetch_rd_capitalization(self, symbol):
        ts_code = _ts_code(symbol)
        balance = self._call(
            "balancesheet", {"ts_code": ts_code},
            "ts_code,end_date,dev_exp")
        income = self._call(
            "income", {"ts_code": ts_code},
            "ts_code,end_date,rd_exp")
        inc_by_period = {str(r.get("end_date")): r.get("rd_exp")
                         for r in income if r.get("rd_exp") is not None}
        candidates = [
            (str(r.get("end_date")), r.get("dev_exp"),
             inc_by_period.get(str(r.get("end_date"))))
            for r in balance if r.get("dev_exp") is not None]
        candidates = [c for c in candidates if c[2] is not None]
        if not candidates:
            return None
        period, dev_exp, rd_exp = max(candidates)
        denom = float(dev_exp) + float(rd_exp)
        if denom <= 0:
            return None
        return {"rd_capitalization_ratio":
                float(dev_exp) / denom * 100, "as_of": period}

    def get_risk_factors(self, code):
        if not self.is_configured():
            return _empty("GUANLAN_TUSHARE_TOKEN未配置，未接入数据源")
        code = "".join(c for c in str(code) if c.isdigit())[-6:]
        with self._cache_lock:
            hit = self._cache.get(code)
            if hit and time.time() - hit[0] < CACHE_TTL:
                return dict(hit[1])
        from .. import resilience
        breaker = resilience.get_breaker("tushare")
        if self._fetcher is None and not breaker.allow():
            return _empty("tushare熔断OPEN，降级无数据")
        out = _empty("")
        out["source"] = "Tushare Pro（pledge_stat/share_float/"
        out["source"] += "balancesheet+income）"
        errors = []
        try:
            pledge = self.fetch_pledge_ratio(code)
            if pledge:
                out["pledge_ratio"] = pledge["pledge_ratio"]
                out["pledge_as_of"] = pledge["as_of"]
        except Exception as e:
            errors.append(f"pledge:{type(e).__name__}: {e}")
        try:
            events = self.fetch_unlock_schedule(code)
            if events is not None:
                out["unlock_events"] = events
                out["unlock_30d_ratio"] = round(
                    sum(e["float_ratio"] for e in events), 4)
        except Exception as e:
            errors.append(f"unlock:{type(e).__name__}: {e}")
        try:
            rd = self.fetch_rd_capitalization(code)
            if rd:
                out["rd_capitalization_ratio"] = \
                    rd["rd_capitalization_ratio"]
                out["rd_as_of"] = rd["as_of"]
        except Exception as e:
            errors.append(f"rd:{type(e).__name__}: {e}")
        out["available"] = any(
            out[k] is not None for k in
            ("pledge_ratio", "unlock_30d_ratio",
             "rd_capitalization_ratio"))
        if errors:
            out["reason"] = "; ".join(errors)[:300]
        elif not out["available"]:
            out["reason"] = "Tushare无该股质押/解禁/研发字段"
        if self._fetcher is None:
            if out["available"]:
                breaker.record_success()
            elif errors:
                # Re-raise classification from the first error text
                # is lossy; record by type name embedded above.
                breaker.record_failure(
                    resilience.classify_error_text(errors[0]),
                    errors[0])
        with self._cache_lock:
            self._cache[code] = (time.time(), dict(out))
        return out


class EastmoneyRiskFactorProvider:
    """质押/解禁 from Eastmoney datacenter; 研发资本化 via the
    optional Tushare provider when a token is configured."""
    name = "eastmoney"

    def __init__(self, tushare_provider=None, fetcher=None,
                 today=None):
        self._tushare = tushare_provider
        self._token = getattr(tushare_provider, "_token", "") or ""
        # fetcher(report, filt, sort, sort_type, page_size)
        #   -> (rows, total); tests inject fixtures.
        self._fetcher = fetcher
        self._today = today
        self._cache = {}
        self._cache_lock = threading.Lock()

    def is_configured(self):
        return True

    def _fetch(self, report, filt, sort, sort_type, page_size):
        if self._fetcher is not None:
            return self._fetcher(report, filt, sort, sort_type,
                                 page_size)
        from . import datacenter
        datacenter.wait_turn()
        return datacenter.fetch_report(
            report, filt, sort=sort, sort_type=sort_type,
            page_size=page_size)

    def fetch_pledge_ratio(self, symbol):
        code = "".join(c for c in str(symbol) if c.isdigit())[-6:]
        rows, _total = self._fetch(
            "RPT_CSDC_LIST", f'(SECURITY_CODE="{code}")',
            "TRADE_DATE", -1, 5)
        rows = [r for r in rows or []
                if r.get("PLEDGE_RATIO") is not None]
        if not rows:
            return None
        latest = max(rows, key=lambda r: str(
            r.get("TRADE_DATE") or ""))
        return {"pledge_ratio": float(latest["PLEDGE_RATIO"]),
                "as_of": str(latest.get("TRADE_DATE") or "")[:10]}

    def fetch_unlock_schedule(self, symbol):
        code = "".join(c for c in str(symbol) if c.isdigit())[-6:]
        today = self._today() if self._today else date.today()
        end = today + timedelta(days=30)
        filt = (f'(SECURITY_CODE="{code}")'
                f"(FREE_DATE>='{today.isoformat()}')"
                f"(FREE_DATE<='{end.isoformat()}')")
        rows, total = self._fetch(
            "RPT_LIFT_STAGE", filt, "FREE_DATE", 1, 100)
        rows = rows or []
        if total and total > len(rows):
            raise RuntimeError(
                f"解禁记录共{total}条，只取到{len(rows)}条，"
                "结果不完整，按空缺处理")
        events = []
        for r in rows:
            if r.get("TOTAL_RATIO") is None and \
                    r.get("FREE_RATIO") is None:
                continue
            events.append({
                "float_date": str(r.get("FREE_DATE") or "")[:10],
                # TOTAL_RATIO/FREE_RATIO are fractions (0.12=12%).
                "float_ratio": (float(r["TOTAL_RATIO"]) * 100
                                if r.get("TOTAL_RATIO") is not None
                                else None),
                "free_ratio": (float(r["FREE_RATIO"]) * 100
                               if r.get("FREE_RATIO") is not None
                               else None),
                "holder_name": r.get("HOLDER_NAME") or "",
                "share_type": r.get("FREE_SHARES_TYPE") or ""})
        return events

    def fetch_rd_capitalization(self, symbol):
        if self._tushare is None:
            return None
        return self._tushare.fetch_rd_capitalization(symbol)

    def get_risk_factors(self, code):
        code = "".join(c for c in str(code) if c.isdigit())[-6:]
        with self._cache_lock:
            hit = self._cache.get(code)
            if hit and time.time() - hit[0] < CACHE_TTL:
                return {**hit[1], "cached": True}
        from .. import resilience
        breaker = resilience.get_breaker("eastmoney_datacenter")
        if self._fetcher is None and not breaker.allow():
            return _empty("东方财富数据中心暂时熔断，质押/解禁降级无数据")
        out = _empty("")
        out["cached"] = False
        out["source"] = ("东方财富股权质押表和限售解禁表"
                         + ("；研发资本化为可选外部源"
                            if self._tushare else ""))
        errors, notes = [], []
        # Serial legs: pledge first, then unlock (wait_turn inside
        # _fetch spaces the actual requests >=1s apart).
        try:
            pledge = self.fetch_pledge_ratio(code)
            if pledge:
                out["pledge_ratio"] = pledge["pledge_ratio"]
                out["pledge_as_of"] = pledge["as_of"]
            else:
                notes.append("质押表无该股记录（空缺，不当成0）")
        except Exception as e:  # noqa: BLE001 - labelled degradation
            errors.append(f"质押没取到：{type(e).__name__}: {e}")
        try:
            events = self.fetch_unlock_schedule(code)
            if events is not None:
                out["unlock_events"] = events
                total_ratios = [e["float_ratio"] for e in events
                                if e["float_ratio"] is not None]
                free_ratios = [e["free_ratio"] for e in events
                               if e["free_ratio"] is not None]
                out["unlock_30d_ratio"] = round(
                    sum(total_ratios), 4) if (
                        not events or total_ratios) else None
                out["unlock_30d_free_ratio"] = round(
                    sum(free_ratios), 4) if free_ratios else (
                        0.0 if not events else None)
        except Exception as e:  # noqa: BLE001 - labelled degradation
            errors.append(f"解禁没取到：{type(e).__name__}: {e}")
        try:
            rd = self.fetch_rd_capitalization(code)
            if rd:
                out["rd_capitalization_ratio"] = \
                    rd["rd_capitalization_ratio"]
                out["rd_as_of"] = rd["as_of"]
            elif self._tushare is None:
                notes.append("研发资本化未配置可选外部源，无数据")
        except Exception as e:  # noqa: BLE001 - labelled degradation
            errors.append(f"研发资本化没取到：{type(e).__name__}: {e}")
        out["available"] = any(
            out[k] is not None for k in
            ("pledge_ratio", "unlock_30d_ratio",
             "rd_capitalization_ratio"))
        out["reason"] = "；".join(errors + notes)[:300]
        if self._fetcher is None:
            if errors and not out["available"]:
                breaker.record_failure(
                    resilience.classify_error_text(errors[0]),
                    errors[0])
            elif not errors:
                breaker.record_success()
        if out["available"] and not errors:
            with self._cache_lock:
                self._cache[code] = (time.time(), dict(out))
        return out


_provider = None
_provider_lock = threading.Lock()


def get_provider():
    """Eastmoney pledge/unlock always; Tushare only adds 研发
    资本化 when a token is configured. Rebuilt if token changes."""
    global _provider
    token = getattr(config, "TUSHARE_TOKEN", "") or ""
    with _provider_lock:
        if _provider is None or \
                getattr(_provider, "_token", "") != token:
            tushare = (TushareRiskFactorProvider(
                token, qps=getattr(config, "TUSHARE_QPS", 2.0),
                timeout=getattr(config, "TUSHARE_TIMEOUT", 15.0))
                if token else None)
            _provider = EastmoneyRiskFactorProvider(
                tushare_provider=tushare)
        return _provider


def reset_provider_for_tests():
    global _provider
    with _provider_lock:
        _provider = None


def risk_factor_check(code, provider=None):
    """One combined red/yellow-line check dict (financial._check
    shape) from provider values; all-None stays 无数据."""
    provider = provider or get_provider()
    try:
        factors = provider.get_risk_factors(code) if code else \
            _empty("无股票代码，未接入数据源")
    except Exception as e:  # provider must never break the card
        factors = _empty(f"风险因子源异常：{type(e).__name__}: {e}")
    pledge = factors.get("pledge_ratio")
    unlock = factors.get("unlock_30d_ratio")
    rd = factors.get("rd_capitalization_ratio")
    if pledge is None and unlock is None and rd is None:
        return {"name": "质押/解禁/研发资本化（红黄线）",
                "label": "无数据",
                "detail": ("全公司质押比例、30天内解禁、研发资本化率："
                           f"{factors.get('reason') or '无数据（空缺）'}，"
                           "红黄线（质押>70%红线、50%-70%黄线等）"
                           "暂无法定量核查，不编造"),
                "factors": factors}
    parts, label = [], "健康"
    if pledge is not None:
        parts.append(
            f"全公司质押比例{pledge:.1f}%（不是控股股东质押比例，"
            f"截至{factors.get('pledge_as_of') or '未知'}；"
            ">70%红线、50%-70%黄线）")
        if pledge > 70:
            label = "异常"
        elif pledge >= 50 and label == "健康":
            label = "关注"
    else:
        parts.append("质押无数据")
    if unlock is not None:
        holders = "、".join(
            e["holder_name"] for e in factors.get("unlock_events") or []
            if e.get("holder_name"))[:60]
        free_ratio = factors.get("unlock_30d_free_ratio")
        parts.append(
            f"30天内解禁占总股本{unlock:.2f}%"
            + (f"、占流通股{free_ratio:.2f}%"
               if free_ratio is not None else "")
            + (f"，股东：{holders}" if holders else "")
            + "；>10%且含创投/财务股东为黄线）")
        if unlock > 10 and label == "健康":
            label = "关注"
    else:
        parts.append("解禁无数据")
    if rd is not None:
        parts.append(
            f"研发资本化率{rd:.1f}%（开发支出/(开发支出+研发费用)，"
            f"截至{factors.get('rd_as_of') or '未知'}；异常升高为黄线）")
        if rd >= 50 and label == "健康":
            label = "关注"
    else:
        parts.append("研发资本化无数据")
    return {"name": "质押/解禁/研发资本化（红黄线）", "label": label,
            "detail": "；".join(parts)
            + f"。来源：{factors.get('source') or '风险因子源'}",
            "factors": factors}
