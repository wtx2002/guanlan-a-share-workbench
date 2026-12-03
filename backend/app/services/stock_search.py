"""Full-market stock search by name / code.

Previously /api/v1/quotes?q= only searched the in-memory snapshot, which is
empty outside trading hours (collector gated to 09:30-11:30 / 13:00-15:00)
and right after startup — so e.g. 达实智能 002421 could not be found at
night. Search now resolves against the whole market:

1. live snapshot rows (trading hours) when it is a full-market snapshot;
2. otherwise the persisted symbol cache (symbol/code/name), fetching live
   quotes only for the matched symbols;
3. if the cache is missing/stale/small, one full paginated listing
   (sina.fetch_symbol_list, ~5581 rows incl. quotes) refreshes the cache
   and, when the snapshot is empty, seeds it with the last close.
"""
import re
import logging
import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from .. import database
from ..sources import sina
logger = logging.getLogger(__name__)

TZ = ZoneInfo("Asia/Shanghai")
CACHE_TTL = 36 * 3600
FULL_MARKET_MIN = 3000
_lock = threading.Lock()
_fail_ts = 0.0  # last full-listing failure (negative cache)


def _norm(q):
    return re.sub(r"\s+", "", str(q or "")).lower()


def _rank(row, q):
    """Lower is better; None = no match. q already normalised."""
    code = str(row.get("code") or "")
    symbol = str(row.get("symbol") or "").lower()
    name = str(row.get("name") or "")
    if q in (code, symbol):
        return 0
    if name == q:
        return 1
    if code.startswith(q) or symbol.startswith(q):
        return 2
    if name.startswith(q):
        return 3
    if q in name:
        return 4
    if q in code or q in symbol:
        return 5
    return None


def rank_rows(rows, q, limit=20):
    q = _norm(q)
    if not q:
        return []
    scored = []
    for r in rows:
        rank = _rank(r, q)
        if rank is not None:
            scored.append((rank, -(r.get("amount") or 0), r))
    scored.sort(key=lambda x: (x[0], x[1]))
    return [r for _, _, r in scored[:limit]]


def _seed_state(state, rows):
    """Seed an empty/small snapshot with a full listing (last close)."""
    if len(rows) < FULL_MARKET_MIN:
        return
    with state.lock:
        if len(state.stocks) < FULL_MARKET_MIN:
            state.stocks = {r["code"]: r for r in rows if r.get("code")}
            # Do not stamp updated_at: seeded rows are the last close,
            # not a live collection; the header must not claim otherwise.


def _full_listing(state):
    rows = sina.fetch_symbol_list("hs_a")
    if len(rows) >= FULL_MARKET_MIN:
        try:
            database.save_symbols(rows, int(time.time()))
        except Exception:
            logger.warning("symbol cache save failed", exc_info=True)
        _seed_state(state, rows)
    return rows


def search_stocks(state, q, limit=20):
    """Fuzzy full-market search; returns quote rows (best match first)."""
    q = _norm(q)
    if not q:
        return []
    with _lock:
        with state.lock:
            live = list(state.stocks.values())
        if len(live) >= FULL_MARKET_MIN:
            return rank_rows(live, q, limit)

        # Snapshot empty/small (off-hours or just started): use the
        # persisted full-market symbol cache, quotes only for matches.
        try:
            symbols, cache_ts = database.load_symbol_cache()
        except Exception:
            logger.warning("symbol cache load failed", exc_info=True)
            symbols, cache_ts = [], 0
        fresh = (len(symbols) >= FULL_MARKET_MIN
                 and int(time.time()) - cache_ts <= CACHE_TTL)
        if fresh:
            matched = rank_rows(symbols, q, limit)
            if not matched:
                return []
            try:
                quotes = sina.fetch_quotes_batch(matched)
            except Exception:
                logger.warning("quote batch failed in search", exc_info=True)
                quotes = []
            by_symbol = {r["symbol"]: r for r in quotes}
            out = []
            for m in matched:  # keep rank order; fall back to cache meta
                row = by_symbol.get(m["symbol"]) or {
                    **m, "price": 0.0, "pct": 0.0, "amount": 0.0,
                    "high": 0.0, "low": 0.0, "open": 0.0, "prev_close": 0.0}
                out.append(row)
            with state.lock:
                # Reuse cache only when a full-market snapshot is
                # already published; seeding an empty state.stocks
                # with 1 searched stock would flip summary() off
                # the persisted full-market override (diagnosis P0-5).
                if len(state.stocks) >= FULL_MARKET_MIN:
                    for r in out:
                        if r.get("code") and r.get("price"):
                            state.stocks.setdefault(r["code"], r)
            return out

        # No usable cache: one full listing (also refreshes the cache).
        # Negative-cache failures so repeated cold searches during a
        # source outage fail fast instead of each waiting ~60s, and
        # surface "source down" instead of a misleading "not found".
        global _fail_ts
        if time.time() - _fail_ts < 60:
            raise RuntimeError("行情源暂时不可达，请稍后重试")
        rows = _full_listing(state)
        merged = {r["code"]: r for r in rows if r.get("code")}
        for r in live:  # live rows win over the listing
            if r.get("code"):
                merged[r["code"]] = r
        hits = rank_rows(list(merged.values()), q, limit)
        if hits:
            return hits
        if len(rows) < FULL_MARKET_MIN:
            _fail_ts = time.time()
            raise RuntimeError("行情源暂时不可达，请稍后重试")
        return []


def resolve_stock(state, symbol_or_code):
    """One quote by symbol/code/name, even with an empty snapshot."""
    key = _norm(symbol_or_code)
    code = "".join(ch for ch in key if ch.isdigit())[-6:]
    with state.lock:
        row = state.stocks.get(code)
    if row:
        return row
    hits = search_stocks(state, key, limit=5)
    for h in hits:
        if h.get("code") == code or _norm(h.get("symbol")) == key:
            return h
    return hits[0] if hits and not code else None
