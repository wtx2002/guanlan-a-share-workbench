"""Board constituent drill-down with cache + honest stale labelling.

Source: Sina sector node (see sources/sina.fetch_board_constituents,
verified 2026-12-03). Fresh cache 60s; on source failure a cached copy
is returned with stale=True and the error text, and with no cache the
error propagates so the API can answer 502 instead of fake rows.
"""
import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from ..sources import sina

TZ = ZoneInfo("Asia/Shanghai")
CACHE_TTL = 60
_cache = {}  # code -> (ts, payload)
_lock = threading.Lock()


def get_constituents(code, board_meta=None, force=False, fetcher=None,
                     now=None):
    code = str(code or "").strip().lower()
    if not sina.BOARD_CODE_RE.match(code):
        raise ValueError(f"invalid board code: {code!r}")
    now = time.time() if now is None else now
    with _lock:
        hit = _cache.get(code)
    if hit and not force and now - hit[0] < CACHE_TTL:
        return {**hit[1], "cached": True}
    fetch = fetcher or sina.fetch_board_constituents
    try:
        items = fetch(code)
    except Exception as e:
        if hit:
            return {**hit[1], "cached": True, "stale": True,
                    "error": f"{type(e).__name__}: {e}"}
        raise
    meta = board_meta or {}
    payload = {
        "code": code,
        "name": meta.get("name") or code,
        "kind": meta.get("kind") or
                ("concept" if code.startswith("gn_") else "industry"),
        "source": "sina_node",
        "source_note": "新浪板块成分（node接口），非官方数据",
        "fetched_at": datetime.fromtimestamp(now, TZ).isoformat(),
        "stale": False, "cached": False, "error": None,
        "total": len(items), "items": items,
    }
    with _lock:
        _cache[code] = (now, payload)
    return payload


def clear_cache():
    with _lock:
        _cache.clear()
