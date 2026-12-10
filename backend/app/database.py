"""SQLite (WAL) storage, schema managed by Alembic migrations.

Persisted: 1-minute aggregates, anomaly/news events, source health,
symbol cache, notes, settings, app state (snapshot summary), alert
cooldowns and watchlist. The collector's validated full-market quote
snapshot is also persisted throttled to ~1/minute (market_snapshots,
zlib-compressed bundle, 7-day retention) so as_of replay reads the
nearest snapshot at/before the cutoff instead of current quotes;
the 15-second live snapshot itself stays in memory.
"""
import contextlib
import json
import logging
import os
import sqlite3
import tempfile
import threading
import time
import urllib.parse

logger = logging.getLogger(__name__)
_lock = threading.Lock()
_conn = None
_db_path = None
_read_local = threading.local()

# Phase 3 storage governance: writers wait instead of failing with
# "database is locked" when a backup/baseline scan holds the DB, and
# WAL + synchronous=NORMAL is the standard durability/speed point
# (a power loss can lose the last transactions, never corrupt).
BUSY_TIMEOUT_MS = 10000



def run_migrations(path):
    """Alembic upgrade head (single schema track; no embedded DDL).

    Migrations use CREATE TABLE IF NOT EXISTS, so upgrading a
    pre-Alembic DB (tables present, no alembic_version) keeps data."""
    from alembic import command
    from alembic.config import Config
    backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cfg = Config(os.path.join(backend_dir, "alembic.ini"))
    cfg.set_main_option("script_location",
                        os.path.join(backend_dir, "migrations"))
    cfg.set_main_option("sqlalchemy.url",
                        "sqlite:///" + os.path.abspath(path))
    # env.py prefers config.DB_PATH; pin it to the DB being initialised.
    from . import config as app_config
    old = app_config.DB_PATH
    app_config.DB_PATH = path
    try:
        command.upgrade(cfg, "head")
    finally:
        app_config.DB_PATH = old


def _apply_pragmas(conn, readonly=False):
    conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
    if readonly:
        conn.execute("PRAGMA query_only=ON")
        conn.execute("PRAGMA trusted_schema=OFF")
    else:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")


def init_db(path):
    global _conn, _db_path
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    run_migrations(path)
    # Close the previous handle/readers (this thread) before swapping
    # so re-init (tests, restore tooling) does not leak file handles
    # that would block unlink/replace on Windows.
    _close_read_conn()
    old, _conn = _conn, None
    if old is not None:
        try:
            old.close()
        except sqlite3.Error:
            logger.warning("closing previous DB handle failed",
                           exc_info=True)
    _conn = sqlite3.connect(path, check_same_thread=False,
                            timeout=BUSY_TIMEOUT_MS / 1000)
    _apply_pragmas(_conn)
    _conn.commit()
    _db_path = path
    return _conn


def _db():
    if _conn is None:
        raise RuntimeError("database not initialised")
    return _conn


# ---- read-only connections (Phase 3 read/write split) ----
# Pure SELECTs run on a per-thread mode=ro connection (WAL allows
# concurrent readers) instead of serialising behind the writer lock,
# so a backup or baseline scan cannot stall API reads. Falls back
# to the main connection under _lock when a read-only handle cannot
# be opened (e.g. :memory: or a vanished file).

def _close_read_conn():
    conn = getattr(_read_local, "ro_conn", None)
    _read_local.ro_conn = None
    _read_local.ro_key = None
    if conn is not None:
        try:
            conn.close()
        except sqlite3.Error:
            pass


def _read_conn():
    if not _db_path or _db_path == ":memory:":
        return None
    try:
        st = os.stat(_db_path)
        key = (os.path.abspath(_db_path), st.st_dev, st.st_ino)
    except OSError:
        return None
    if getattr(_read_local, "ro_key", None) == key \
            and getattr(_read_local, "ro_conn", None) is not None:
        return _read_local.ro_conn
    _close_read_conn()
    try:
        uri = ("file:" + urllib.parse.quote(os.path.abspath(_db_path))
               + "?mode=ro")
        conn = sqlite3.connect(uri, uri=True, check_same_thread=False,
                               timeout=BUSY_TIMEOUT_MS / 1000)
        _apply_pragmas(conn, readonly=True)
    except sqlite3.Error:
        logger.warning("read-only DB open failed; using main handle",
                       exc_info=True)
        return None
    _read_local.ro_conn, _read_local.ro_key = conn, key
    return conn


@contextlib.contextmanager
def _read_guard():
    conn = _read_conn()
    if conn is None:
        with _lock:
            _read_local.conn = _db()
            try:
                yield
            finally:
                _read_local.conn = None
    else:
        _read_local.conn = conn
        try:
            yield
        finally:
            _read_local.conn = None


def _rdb():
    """Connection for the current _read_guard block."""
    return getattr(_read_local, "conn", None) or _db()


def save_minute_aggregate(minute, summary):
    with _lock:
        _db().execute(
            "INSERT OR REPLACE INTO minute_aggregates VALUES(?,?,?,?,?,?,?)",
            (minute, summary["up"], summary["down"], summary["flat"],
             summary["total_amount"], summary["median_pct"], summary["stock_count"]))
        _db().commit()


def save_anomaly(ts, event):
    with _lock:
        _db().execute(
            "INSERT INTO anomaly_events(ts,kind,code,name,payload) VALUES(?,?,?,?,?)",
            (ts, event.get("kind"), event.get("code"), event.get("name"),
             json.dumps(event, ensure_ascii=False)))
        _db().commit()


def news_first_seen(hash_value):
    """Persisted first-seen time (ISO str) for a news hash, or None.

    The row ts is the epoch when this system first stored the item;
    payload first_seen_at (newer rows) takes precedence."""
    if not hash_value:
        return None
    with _read_guard():
        row = _rdb().execute(
            "SELECT ts,payload FROM news_events WHERE hash=?",
            (hash_value,)).fetchone()
    if not row:
        return None
    try:
        payload = json.loads(row[1] or "{}")
    except ValueError:
        payload = {}
    if payload.get("first_seen_at"):
        return payload["first_seen_at"]
    from datetime import datetime
    from zoneinfo import ZoneInfo
    return datetime.fromtimestamp(
        row[0], ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d %H:%M:%S")


def save_news(ts, item):
    """Store a news item once; ts is first-seen epoch. The payload
    carries first_seen_at so evidence replay can use
    max(published_at, first_seen_at)."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    item = dict(item)
    item.setdefault("first_seen_at", datetime.fromtimestamp(
        ts, ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d %H:%M:%S"))
    with _lock:
        cur = _db().execute(
            "INSERT OR IGNORE INTO news_events(ts,source,score,text,payload,hash)"
            " VALUES(?,?,?,?,?,?)",
            (ts, item.get("source"), item.get("score", 0), item.get("text", ""),
             json.dumps(item, ensure_ascii=False), item.get("hash")))
        _db().commit()
        return cur.rowcount > 0


def save_health(source, ok, ts, error="", latency_ms=0):
    with _lock:
        _db().execute(
            "INSERT INTO source_health VALUES(?,?,?,?,?)"
            " ON CONFLICT(source) DO UPDATE SET ok=excluded.ok,"
            " last_success=CASE WHEN excluded.ok THEN excluded.last_success"
            " ELSE source_health.last_success END,"
            " last_error=excluded.last_error, latency_ms=excluded.latency_ms",
            (source, 1 if ok else 0, ts if ok else 0, error, latency_ms))
        _db().commit()


def load_symbol_cache():
    """All cached symbols (any size) + newest updated_at; ([], 0) if none."""
    with _read_guard():
        rows = _rdb().execute(
            "SELECT symbol,code,name,MAX(updated_at) FROM symbol_cache"
            " GROUP BY symbol").fetchall()
    if not rows:
        return [], 0
    return ([{"symbol": r[0], "code": r[1], "name": r[2]} for r in rows],
            max(r[3] or 0 for r in rows))


def load_symbols():
    symbols, cache_ts = load_symbol_cache()
    if len(symbols) < 3000:
        return None, 0
    return symbols, cache_ts


def save_symbols(rows, ts):
    with _lock:
        _db().executemany(
            "INSERT OR REPLACE INTO symbol_cache VALUES(?,?,?,?)",
            [(r["symbol"], r["code"], r.get("name", ""), ts)
             for r in rows if r.get("symbol") and r.get("code")])
        _db().commit()


def recent(table, limit=50):
    with _read_guard():
        rows = _rdb().execute(
            f"SELECT payload FROM {table} ORDER BY id DESC LIMIT ?",
            (limit,)).fetchall()
    return [json.loads(r[0]) for r in rows]


def health_rows():
    """Persisted health + live breaker state (error_type /
    breaker_state). Breakers are in-process; a source with no
    breaker activity reports CLOSED and classifies its stored
    last_error text. No schema change."""
    from . import resilience
    with _read_guard():
        rows = _rdb().execute(
            "SELECT source,ok,last_success,last_error,latency_ms"
            " FROM source_health").fetchall()
    out = []
    for r in rows:
        snap = resilience.breaker_snapshot(r[0])
        out.append({
            "source": r[0], "ok": bool(r[1]), "last_success": r[2],
            "last_error": r[3], "latency_ms": r[4],
            "error_type": snap["error_type"] or (
                resilience.classify_error_text(r[3])
                if not r[1] else None),
            "breaker_state": snap["breaker_state"],
            "consecutive_failures": snap["consecutive_failures"],
            "retry_after_secs": snap["retry_after_secs"]})
    return out


def list_notes(limit=100, symbol=""):
    with _read_guard():
        if symbol:
            rows = _rdb().execute(
                "SELECT id,ts,title,body,tags,symbol FROM notes"
                " WHERE symbol=? ORDER BY id DESC LIMIT ?",
                (symbol, limit)).fetchall()
        else:
            rows = _rdb().execute(
                "SELECT id,ts,title,body,tags,symbol FROM notes"
                " ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [{"id": r[0], "ts": r[1], "title": r[2], "body": r[3],
             "tags": json.loads(r[4] or "[]"), "symbol": r[5] or ""}
            for r in rows]


def add_note(ts, title, body, tags, symbol=""):
    with _lock:
        cur = _db().execute(
            "INSERT INTO notes(ts,title,body,tags,symbol) VALUES(?,?,?,?,?)",
            (ts, title, body, json.dumps(tags or [], ensure_ascii=False),
             symbol or ""))
        _db().commit()
        return cur.lastrowid


def update_note(note_id, title=None, body=None, tags=None, symbol=None):
    fields, values = [], []
    for col, val in (("title", title), ("body", body), ("symbol", symbol)):
        if val is not None:
            fields.append(f"{col}=?")
            values.append(val)
    if tags is not None:
        fields.append("tags=?")
        values.append(json.dumps(tags, ensure_ascii=False))
    if not fields:
        return False
    with _lock:
        cur = _db().execute(
            f"UPDATE notes SET {','.join(fields)} WHERE id=?",
            (*values, note_id))
        _db().commit()
        return cur.rowcount > 0


def delete_note(note_id):
    with _lock:
        cur = _db().execute("DELETE FROM notes WHERE id=?", (note_id,))
        _db().commit()
        return cur.rowcount > 0


# ---- settings / app state / cooldowns / watchlist (persisted) ----

def get_setting(key, default=None):
    with _read_guard():
        row = _rdb().execute("SELECT value FROM settings WHERE key=?",
                            (key,)).fetchone()
    return json.loads(row[0]) if row else default


def set_setting(key, value):
    with _lock:
        _db().execute(
            "INSERT INTO settings VALUES(?,?,?) ON CONFLICT(key) DO UPDATE"
            " SET value=excluded.value, updated_at=excluded.updated_at",
            (key, json.dumps(value, ensure_ascii=False), int(time.time())))
        _db().commit()


def all_settings():
    with _read_guard():
        rows = _rdb().execute("SELECT key,value FROM settings").fetchall()
    return {k: json.loads(v) for k, v in rows}


def save_state(key, value):
    with _lock:
        _db().execute(
            "INSERT INTO app_state VALUES(?,?,?) ON CONFLICT(key) DO UPDATE"
            " SET value=excluded.value, updated_at=excluded.updated_at",
            (key, json.dumps(value, ensure_ascii=False), int(time.time())))
        _db().commit()


def load_state(key, default=None):
    with _read_guard():
        row = _rdb().execute("SELECT value FROM app_state WHERE key=?",
                            (key,)).fetchone()
    return json.loads(row[0]) if row else default


def load_cooldowns():
    with _read_guard():
        rows = _rdb().execute("SELECT key,ts FROM alert_cooldowns").fetchall()
    return {k: ts for k, ts in rows}


def save_cooldowns(alerts):
    with _lock:
        _db().executemany(
            "INSERT INTO alert_cooldowns VALUES(?,?) ON CONFLICT(key)"
            " DO UPDATE SET ts=excluded.ts",
            [(k, int(v)) for k, v in alerts.items()])
        _db().commit()


def list_watchlist():
    with _read_guard():
        rows = _rdb().execute(
            "SELECT symbol,code,name,added_at FROM watchlist"
            " ORDER BY added_at").fetchall()
    return [{"symbol": r[0], "code": r[1], "name": r[2], "added_at": r[3]}
            for r in rows]


def add_watch(symbol, code, name):
    with _lock:
        _db().execute("INSERT OR REPLACE INTO watchlist VALUES(?,?,?,?)",
                      (symbol, code, name, int(time.time())))
        _db().commit()


def remove_watch(symbol):
    with _lock:
        cur = _db().execute("DELETE FROM watchlist WHERE symbol=?", (symbol,))
        _db().commit()
        return cur.rowcount > 0


def minute_history(limit=240):
    with _read_guard():
        rows = _rdb().execute(
            "SELECT minute,up,down,flat,total_amount,median_pct,stock_count"
            " FROM minute_aggregates ORDER BY minute DESC LIMIT ?",
            (limit,)).fetchall()
    return [{"minute": r[0], "up": r[1], "down": r[2], "flat": r[3],
             "total_amount": r[4], "median_pct": r[5], "stock_count": r[6]}
            for r in reversed(rows)]


# ---- anomaly history / stats + picks snapshots (turn21 merge) ----

def _day_bounds(date_str):
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    start = datetime.fromisoformat(date_str).replace(
        tzinfo=ZoneInfo("Asia/Shanghai"))
    return int(start.timestamp()), int((start + timedelta(days=1)).timestamp())


def filter_day_anomalies(items, day=None):
    """Keep only anomalies whose ts falls on `day` (Asia/Shanghai).

    Default day is today in Asia/Shanghai. Items without a usable ts
    are dropped: an undated record must never be shown as today's.
    """
    from datetime import datetime
    from zoneinfo import ZoneInfo
    tz = ZoneInfo("Asia/Shanghai")
    target = day or datetime.now(tz).date()
    out = []
    for a in items or []:
        ts = a.get("ts")
        try:
            if ts and datetime.fromtimestamp(float(ts), tz).date() == target:
                out.append(a)
        except (TypeError, ValueError, OverflowError, OSError):
            continue
    return out


def today_anomalies(limit=100):
    """Today's (Asia/Shanghai) persisted anomalies, newest first."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    today = datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()
    return anomaly_history(date=today, limit=limit)


def anomaly_history(date="", kind="", code="", limit=200):
    sql = "SELECT id,ts,payload FROM anomaly_events WHERE 1=1"
    args = []
    if date:
        lo, hi = _day_bounds(date)
        sql += " AND ts>=? AND ts<?"
        args += [lo, hi]
    if kind:
        sql += " AND kind=?"
        args.append(kind)
    if code:
        sql += " AND code=?"
        args.append(code)
    sql += " ORDER BY ts DESC, id DESC LIMIT ?"
    args.append(limit)
    with _read_guard():
        rows = _rdb().execute(sql, args).fetchall()
    out = []
    for rid, ts, payload in rows:
        item = json.loads(payload)
        item.setdefault("ts", ts)
        item["id"] = rid
        out.append(item)
    return out


def anomaly_days(limit=30):
    """Per-day anomaly counts, newest first (Asia/Shanghai days).

    Aggregated in SQL over idx_anomaly_events_ts; the old version
    pulled every ts into Python, and /api/v1/ready calls this."""
    with _read_guard():
        rows = _rdb().execute(
            "SELECT date(ts,'unixepoch','+8 hours') AS day, COUNT(*)"
            " FROM anomaly_events WHERE ts IS NOT NULL"
            " GROUP BY day ORDER BY day DESC LIMIT ?",
            (int(limit),)).fetchall()
    return [{"date": d, "count": c} for d, c in rows if d]


def anomaly_stats(date="", kind=""):
    items = anomaly_history(date=date, kind=kind, limit=100000)
    by_kind, stocks, sectors = {}, {}, {}
    for it in items:
        by_kind[it.get("kind")] = by_kind.get(it.get("kind"), 0) + 1
        bucket = sectors if it.get("sector_kind") else stocks
        key = it.get("code")
        row = bucket.setdefault(key, {"code": key, "name": it.get("name"),
                                      "count": 0, "max_pct": None})
        row["count"] += 1
        if it.get("pct") is not None:
            row["max_pct"] = max(row["max_pct"] or -999, it["pct"])
    def top(b):
        return sorted(b.values(), key=lambda r: -r["count"])[:15]
    return {"date": date or None, "total": len(items), "by_kind": by_kind,
            "top_stocks": top(stocks), "top_sectors": top(sectors)}


def save_picks_snapshot(date, board, items, score_version="unknown",
                        snapshot_id="unknown", research_as_of="unknown",
                        config_version="unknown",
                        evidence_hash="unknown"):
    """Append one board version for a date (never overwrite).

    Same-day intraday saves each get their own version (per
    date+board sequence starting at 1, plus the row id as
    version_id) so before/after ranking comparison keeps the first
    version. Stamped with scoring version / market snapshot /
    research as-of ('unknown' when absent; never guessed).
    Returns {"version", "version_id", "created_at"}."""
    created = int(time.time())
    with _lock:
        row = _db().execute(
            "SELECT COALESCE(MAX(version),0) FROM picks_snapshots"
            " WHERE date=? AND board=?", (date, board)).fetchone()
        version = int(row[0] or 0) + 1
        cur = _db().execute(
            "INSERT INTO picks_snapshots(date,board,payload,created_at,"
            "score_version,snapshot_id,research_as_of,config_version,"
            "evidence_hash,version)"
            " VALUES(?,?,?,?,?,?,?,?,?,?)",
            (date, board, json.dumps(items, ensure_ascii=False),
             created, str(score_version or "unknown"),
             str(snapshot_id or "unknown"),
             str(research_as_of or "unknown"),
             str(config_version or "unknown"),
             str(evidence_hash or "unknown"), version))
        _db().commit()
        return {"version": version, "version_id": cur.lastrowid,
                "created_at": created}


def picks_dates(limit=60):
    with _read_guard():
        rows = _rdb().execute(
            "SELECT DISTINCT date FROM picks_snapshots"
            " ORDER BY date DESC LIMIT ?", (limit,)).fetchall()
    return [r[0] for r in rows]


def _picks_snapshot_row(r):
    # _PICKS_COLS order; tolerate legacy rows without version/id.
    return {"date": r[0], "board": r[1],
            "items": json.loads(r[2] or "[]"), "created_at": r[3],
            "score_version": r[4] or "unknown",
            "snapshot_id": r[5] or "unknown",
            "research_as_of": r[6] or "unknown",
            "config_version": (r[7] if len(r) > 7 else None)
            or "unknown",
            "evidence_hash": (r[8] if len(r) > 8 else None)
            or "unknown",
            "version": (r[9] if len(r) > 9 else None) or 1,
            "version_id": r[10] if len(r) > 10 else None}


_PICKS_COLS = ("date,board,payload,created_at,score_version,"
               "snapshot_id,research_as_of,config_version,"
               "evidence_hash,version,id")


def get_picks_snapshot_meta(date, board, version=None):
    """Snapshot items + metadata; latest version unless `version`
    (per date+board sequence) is given. None if absent."""
    sql = (f"SELECT {_PICKS_COLS} FROM picks_snapshots"
           " WHERE date=? AND board=?")
    args = [date, board]
    if version is not None:
        sql += " AND version=?"
        args.append(int(version))
    sql += " ORDER BY version DESC, id DESC LIMIT 1"
    with _read_guard():
        row = _rdb().execute(sql, args).fetchone()
    return _picks_snapshot_row(row) if row else None


def get_picks_snapshot(date, board, version=None):
    meta = get_picks_snapshot_meta(date, board, version=version)
    return meta["items"] if meta else None


def list_picks_versions(date, board):
    """All saved versions of one date+board, oldest first (metadata
    only, no items) for intraday before/after comparison."""
    with _read_guard():
        rows = _rdb().execute(
            f"SELECT {_PICKS_COLS} FROM picks_snapshots"
            " WHERE date=? AND board=?"
            " ORDER BY version ASC, id ASC", (date, board)).fetchall()
    out = []
    for r in rows:
        row = _picks_snapshot_row(r)
        row["count"] = len(row.pop("items"))
        out.append(row)
    return out


def list_picks_snapshots(board, date_from="", date_to=""):
    """All snapshot versions for a board in [date_from, date_to],
    ordered date/version ascending (empty bound = open). Multiple
    same-day versions all appear; consumers keying by date see the
    latest version last."""
    sql = (f"SELECT {_PICKS_COLS} FROM picks_snapshots WHERE board=?")
    args = [board]
    if date_from:
        sql += " AND date>=?"
        args.append(date_from)
    if date_to:
        sql += " AND date<=?"
        args.append(date_to)
    sql += " ORDER BY date ASC, version ASC, id ASC"
    with _read_guard():
        rows = _rdb().execute(sql, args).fetchall()
    return [_picks_snapshot_row(r) for r in rows]


# ---- market snapshots (historical replay; ~1/min, 7-day retention) ----

# One compressed full-market bundle per minute is ~240 rows/trading
# day; keep 7 calendar days of market data (relative to the newest
# saved snapshot's as_of, so pruning follows data time, not wall
# clock) and prune older rows on each save. Daily picks_snapshots
# remain the long-term board record; this table is for intraday
# as_of replay of board / card / report quotes.
MARKET_SNAPSHOT_RETENTION_DAYS = 7


# A full-market bundle is a few MB of JSON; 64 MiB is generous
# headroom while still bounding a planted decompression bomb.
MAX_SNAPSHOT_PAYLOAD_BYTES = 64 * 1024 * 1024


def _zlib_decompress_capped(raw, max_bytes=MAX_SNAPSHOT_PAYLOAD_BYTES):
    import zlib
    obj = zlib.decompressobj()
    out = obj.decompress(raw, max_bytes + 1)
    if len(out) > max_bytes or obj.unconsumed_tail:
        raise ValueError("compressed payload exceeds size cap")
    return out


def _snapshot_time_str(value):
    """Normalise a time value to 'YYYY-MM-DD HH:MM:SS' Asia/Shanghai
    (lexicographically comparable), or None if unparseable."""
    if value is None or value == "":
        return None
    from datetime import datetime
    from zoneinfo import ZoneInfo
    tz = ZoneInfo("Asia/Shanghai")
    if isinstance(value, datetime):
        moment = value if value.tzinfo else value.replace(tzinfo=tz)
        return moment.astimezone(tz).strftime("%Y-%m-%d %H:%M:%S")
    text = str(value).strip()
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        moment = None
    if moment is not None:
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=tz)
        return moment.astimezone(tz).strftime("%Y-%m-%d %H:%M:%S")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text[:19], fmt).strftime(
                "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
    return None


def _snapshot_availability(quote_time, collected_at, created_at):
    """(available_at_str, status) for one market snapshot row.

    Replay visibility needs BOTH the quote moment and the moment
    the system actually had the bundle: available_at =
    max(quote_time, collected_at). A 10:00 quote collected at
    10:04 was not visible to a 10:01 replay (2026-12-10 review).
    When collected_at is missing the row's created_at (ingested
    epoch) is the conservative fallback and is labelled as such;
    when both are missing/unusable the snapshot is unverifiable
    and (None, 'unknown_missing_ingested_time') excludes it from
    replay rather than assuming it was visible at quote_time."""
    quote = _snapshot_time_str(quote_time)
    collected = _snapshot_time_str(collected_at)
    if collected:
        return (max(quote, collected) if quote else collected,
                "known")
    created = None
    try:
        epoch = float(created_at)
    except (TypeError, ValueError):
        epoch = 0
    if epoch > 1e8:
        from datetime import datetime
        from zoneinfo import ZoneInfo
        created = datetime.fromtimestamp(
            epoch, ZoneInfo("Asia/Shanghai")).strftime(
                "%Y-%m-%d %H:%M:%S")
    if created:
        return (max(quote, created) if quote else created,
                "collected_at_missing_used_created_at")
    return None, "unknown_missing_ingested_time"


def save_market_snapshot(snapshot_id, quote_time, stocks, sectors=None,
                         snapshot=None, indices=None, collected_at=None,
                         trading_phase="",
                         retention_days=MARKET_SNAPSHOT_RETENTION_DAYS):
    """Persist one validated snapshot bundle for as_of replay.

    as_of = quote_time (the market moment the quotes describe);
    get_market_snapshot_as_of(cutoff) additionally requires the
    ingested/collected moment at/before the cutoff, so a quote
    collected after the cutoff cannot leak into that replay.
    Payload is zlib-compressed JSON
    {stocks, sectors, indices, snapshot}. Rows older than
    retention_days before this snapshot's as_of are pruned.
    Returns True when stored, False when snapshot_id/quote_time
    are unusable (never guesses a time)."""
    as_of = _snapshot_time_str(quote_time)
    if not snapshot_id or as_of is None:
        return False
    import zlib
    from datetime import datetime, timedelta
    stock_rows = [dict(r) for r in (stocks or [])]
    payload = zlib.compress(json.dumps(
        {"stocks": stock_rows, "sectors": sectors or {},
         "indices": indices or [], "snapshot": snapshot or {}},
        ensure_ascii=False).encode("utf-8"))
    cutoff = (datetime.strptime(as_of, "%Y-%m-%d %H:%M:%S")
              - timedelta(days=retention_days)).strftime(
                  "%Y-%m-%d %H:%M:%S")
    with _lock:
        _db().execute(
            "INSERT INTO market_snapshots(snapshot_id,as_of,quote_time,"
            "collected_at,trading_phase,stock_count,payload,created_at)"
            " VALUES(?,?,?,?,?,?,?,?)"
            " ON CONFLICT(snapshot_id) DO UPDATE SET"
            " as_of=excluded.as_of, quote_time=excluded.quote_time,"
            " collected_at=excluded.collected_at,"
            " trading_phase=excluded.trading_phase,"
            " stock_count=excluded.stock_count,"
            " payload=excluded.payload, created_at=excluded.created_at",
            (str(snapshot_id), as_of, as_of,
             _snapshot_time_str(collected_at), trading_phase or "",
             len(stock_rows), payload, int(time.time())))
        _db().execute("DELETE FROM market_snapshots WHERE as_of<?",
                      (cutoff,))
        _db().commit()
    return True


def get_market_snapshot_as_of(as_of):
    """Nearest persisted snapshot visible at the cutoff, or None.

    Visible means quote_time (as_of) <= cutoff AND the ingested/
    collected moment <= cutoff (see _snapshot_availability): a
    10:00 quote collected 10:04 does not enter a 10:01 replay;
    the nearest earlier visible snapshot is returned instead.
    Rows with no usable ingested time are excluded conservatively.

    Returns a collector-bundle-shaped dict {stocks, sectors, indices,
    snapshot:{ok, snapshot_id, quote_time, collected_at, as_of,
    available_at, availability_status,
    snapshot_source:'market_snapshots_db'}, snapshot_id, as_of,
    quote_time, collected_at, available_at, availability_status}.
    No visible snapshot means None (insufficient_data upstream),
    not current quotes in disguise."""
    cutoff = _snapshot_time_str(as_of)
    if cutoff is None:
        return None
    with _read_guard():
        rows = _rdb().execute(
            "SELECT snapshot_id,as_of,quote_time,collected_at,"
            "trading_phase,created_at FROM market_snapshots"
            " WHERE as_of<=? ORDER BY as_of DESC, id DESC",
            (cutoff,)).fetchall()
        chosen = None
        for candidate in rows:
            available_at, status = _snapshot_availability(
                candidate[2] or candidate[1], candidate[3],
                candidate[5])
            if available_at is not None and available_at <= cutoff:
                chosen = (candidate, available_at, status)
                break
        if chosen is None:
            return None
        meta, available_at, availability_status = chosen
        row = _rdb().execute(
            "SELECT payload FROM market_snapshots"
            " WHERE snapshot_id=?", (meta[0],)).fetchone()
    if not row:
        return None
    row = (meta[0], meta[1], meta[2], meta[3], meta[4], row[0])
    import zlib
    raw = row[5]
    try:
        text = _zlib_decompress_capped(raw).decode("utf-8") \
            if isinstance(raw, (bytes, bytearray)) else raw
        bundle = json.loads(text)
    except (ValueError, zlib.error):
        logger.warning("market snapshot %s payload unreadable", row[0],
                       exc_info=True)
        return None
    report = dict(bundle.get("snapshot") or {})
    report.update({"ok": True, "snapshot_id": row[0],
                   "quote_time": row[2], "collected_at": row[3],
                   "available_at": available_at,
                   "ingested_at": available_at,
                   "availability_status": availability_status,
                   "trading_phase": row[4] or report.get(
                       "trading_phase", ""),
                   "as_of": row[1],
                   "snapshot_source": "market_snapshots_db"})
    return {"stocks": bundle.get("stocks") or [],
            "sectors": bundle.get("sectors") or {},
            "indices": bundle.get("indices") or [],
            "snapshot": report, "snapshot_id": row[0],
            "as_of": row[1], "quote_time": row[2],
            "collected_at": row[3],
            "available_at": available_at,
            "ingested_at": available_at,
            "availability_status": availability_status}


def same_time_amount_baseline(moment, max_days=5, window_minutes=20):
    """Historical same-time-of-day amount baseline per code.

    From persisted market_snapshots on dates strictly before the
    research moment's date (never same-day/future data, and only
    rows ingested at/before the moment, so a late-backfilled
    prior-day snapshot cannot leak into an earlier replay): for
    each of up to max_days prior dates, the
    snapshot nearest the moment's time of day within window_minutes
    contributes each stock's cumulative amount; the baseline is the
    mean across those dates. Returns ({code: amount}, meta) where
    meta names the dates/times used; empty dict + meta when no
    historical snapshot qualifies (callers must label the baseline
    missing, not invent one)."""
    moment_str = _snapshot_time_str(moment)
    meta = {"source": "market_snapshots_same_time",
            "dates": [], "snapshot_times": [], "codes": 0,
            "window_minutes": window_minutes}
    if moment_str is None:
        return {}, meta
    from datetime import datetime
    moment_dt = datetime.strptime(moment_str, "%Y-%m-%d %H:%M:%S")
    day_start = moment_dt.replace(hour=0, minute=0, second=0)
    with _read_guard():
        rows = _rdb().execute(
            "SELECT snapshot_id,as_of,quote_time,collected_at,"
            "created_at FROM market_snapshots"
            " WHERE as_of<? ORDER BY as_of DESC",
            (day_start.strftime("%Y-%m-%d %H:%M:%S"),)).fetchall()
    nearest = {}
    for snapshot_id, as_of, quote_time, collected_at, created_at \
            in rows:
        available_at, _status = _snapshot_availability(
            quote_time or as_of, collected_at, created_at)
        if available_at is None or available_at > moment_str:
            continue
        try:
            snap_dt = datetime.strptime(as_of, "%Y-%m-%d %H:%M:%S")
        except (TypeError, ValueError):
            continue
        delta_min = abs((snap_dt.replace(year=moment_dt.year,
                                         month=moment_dt.month,
                                         day=moment_dt.day)
                         - moment_dt).total_seconds()) / 60
        if delta_min > window_minutes:
            continue
        day = as_of[:10]
        if day not in nearest or delta_min < nearest[day][0]:
            nearest[day] = (delta_min, snapshot_id, as_of)
    chosen = [nearest[d] for d in sorted(nearest, reverse=True)
              [:max_days]]
    if not chosen:
        return {}, meta
    totals, counts = {}, {}
    import zlib
    with _read_guard():
        payloads = []
        for _delta, snapshot_id, as_of in chosen:
            row = _rdb().execute(
                "SELECT payload FROM market_snapshots"
                " WHERE snapshot_id=?", (snapshot_id,)).fetchone()
            if row:
                payloads.append((as_of, row[0]))
    used_times = []
    for as_of, raw in payloads:
        try:
            text = _zlib_decompress_capped(raw).decode("utf-8") \
                if isinstance(raw, (bytes, bytearray)) else raw
            stocks = json.loads(text).get("stocks") or []
        except (ValueError, zlib.error):
            logger.warning("baseline snapshot %s unreadable", as_of,
                           exc_info=True)
            continue
        used_times.append(as_of)
        for s in stocks:
            code = str(s.get("code") or "")
            try:
                amount = float(s.get("amount") or 0)
            except (TypeError, ValueError):
                amount = 0.0
            if code and amount > 0:
                totals[code] = totals.get(code, 0.0) + amount
                counts[code] = counts.get(code, 0) + 1
    baseline = {c: totals[c] / counts[c] for c in totals}
    meta.update({"dates": sorted({t[:10] for t in used_times}),
                 "snapshot_times": sorted(used_times),
                 "codes": len(baseline)})
    return baseline, meta


def intraday_stock_series(code, moment, max_points=24):
    """Today's intraday segment for one stock from persisted
    snapshots: same date as moment, quote_time <= moment AND
    ingested/collected <= moment only (a 10:00 point collected
    10:04 is not a 10:01 replay point), evenly sampled to
    max_points. Returns [{time, price, amount, available_at,
    availability_status}]; empty when no snapshot covers the
    segment (caller labels it missing, never fabricates)."""
    moment_str = _snapshot_time_str(moment)
    if moment_str is None or not code:
        return []
    day = moment_str[:10]
    with _read_guard():
        raw_rows = _rdb().execute(
            "SELECT snapshot_id,as_of,quote_time,collected_at,"
            "created_at FROM market_snapshots"
            " WHERE as_of>=? AND as_of<=? ORDER BY as_of",
            (day + " 00:00:00", moment_str)).fetchall()
    rows = []
    for snapshot_id, as_of, quote_time, collected_at, created_at \
            in raw_rows:
        available_at, status = _snapshot_availability(
            quote_time or as_of, collected_at, created_at)
        if available_at is None or available_at > moment_str:
            continue
        rows.append((snapshot_id, as_of, available_at, status))
    if not rows:
        return []
    if len(rows) > max_points:
        step = (len(rows) - 1) / (max_points - 1)
        rows = [rows[round(i * step)] for i in range(max_points)]
    import zlib
    points = []
    with _read_guard():
        payloads = []
        for snapshot_id, as_of, available_at, status in rows:
            row = _rdb().execute(
                "SELECT payload FROM market_snapshots"
                " WHERE snapshot_id=?", (snapshot_id,)).fetchone()
            if row:
                payloads.append((as_of, available_at, status,
                                 row[0]))
    for as_of, available_at, status, raw in payloads:
        try:
            text = _zlib_decompress_capped(raw).decode("utf-8") \
                if isinstance(raw, (bytes, bytearray)) else raw
            stocks = json.loads(text).get("stocks") or []
        except (ValueError, zlib.error):
            logger.warning("intraday snapshot %s unreadable", as_of,
                           exc_info=True)
            continue
        hit = next((s for s in stocks
                    if str(s.get("code") or "") == str(code)), None)
        if hit and hit.get("price"):
            points.append({"time": as_of, "price": hit["price"],
                           "amount": hit.get("amount"),
                           "available_at": available_at,
                           "availability_status": status})
    return points


def delete_market_snapshot(snapshot_id):
    with _lock:
        cur = _db().execute(
            "DELETE FROM market_snapshots WHERE snapshot_id=?",
            (str(snapshot_id),))
        _db().commit()
        return cur.rowcount > 0


# ---- research hypotheses (falsifiable per-stock claims) ----

HYPOTHESIS_STATUSES = ("open", "confirmed", "refuted",
                       "inconclusive", "closed")

_HYPOTHESIS_COLS = ("id,symbol,code,hypothesis,confirm_conditions,"
                    "refute_conditions,outcome,status,evidence_refs,"
                    "created_at,updated_at")


def _evidence_list(value):
    if value is None:
        return []
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except ValueError:
            return [value] if value else []
        return parsed if isinstance(parsed, list) else [parsed]
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


def _hypothesis_row(r):
    return {"id": r[0], "symbol": r[1] or "", "code": r[2] or "",
            "hypothesis": r[3] or "",
            "confirm_conditions": r[4] or "",
            "refute_conditions": r[5] or "", "outcome": r[6] or "",
            "status": r[7] or "open",
            "evidence_refs": _evidence_list(r[8]),
            "created_at": r[9], "updated_at": r[10]}


def _check_hypothesis_status(status):
    if status not in HYPOTHESIS_STATUSES:
        raise ValueError(
            f"unknown hypothesis status: {status!r}"
            f" (expected one of {', '.join(HYPOTHESIS_STATUSES)})")
    return status


def create_hypothesis(symbol="", code="", hypothesis="",
                      confirm_conditions="", refute_conditions="",
                      outcome="", status="open", evidence_refs=None,
                      ts=None):
    _check_hypothesis_status(status)
    now = int(ts if ts is not None else time.time())
    with _lock:
        cur = _db().execute(
            "INSERT INTO research_hypotheses(symbol,code,hypothesis,"
            "confirm_conditions,refute_conditions,outcome,status,"
            "evidence_refs,created_at,updated_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?)",
            ((symbol or "").lower(), code or "", hypothesis or "",
             confirm_conditions or "", refute_conditions or "",
             outcome or "", status,
             json.dumps(_evidence_list(evidence_refs),
                        ensure_ascii=False), now, now))
        _db().commit()
        row = _db().execute(
            f"SELECT {_HYPOTHESIS_COLS} FROM research_hypotheses"
            " WHERE id=?", (cur.lastrowid,)).fetchone()
    return _hypothesis_row(row)


def get_hypothesis(hypothesis_id):
    with _read_guard():
        row = _rdb().execute(
            f"SELECT {_HYPOTHESIS_COLS} FROM research_hypotheses"
            " WHERE id=?", (hypothesis_id,)).fetchone()
    return _hypothesis_row(row) if row else None


def list_hypotheses(symbol="", code="", status="", limit=100):
    sql = f"SELECT {_HYPOTHESIS_COLS} FROM research_hypotheses WHERE 1=1"
    args = []
    if symbol:
        sql += " AND symbol=?"
        args.append(symbol.lower())
    if code:
        sql += " AND code=?"
        args.append(code)
    if status:
        sql += " AND status=?"
        args.append(_check_hypothesis_status(status))
    sql += " ORDER BY id DESC LIMIT ?"
    args.append(limit)
    with _read_guard():
        rows = _rdb().execute(sql, args).fetchall()
    return [_hypothesis_row(r) for r in rows]


def update_hypothesis(hypothesis_id, symbol=None, code=None,
                      hypothesis=None, confirm_conditions=None,
                      refute_conditions=None, outcome=None, status=None,
                      evidence_refs=None, ts=None):
    """Partial update; returns the updated row, or None if absent.
    Fields left as None are untouched (pass '' / [] to clear)."""
    fields, values = [], []
    for col, val in (("symbol", symbol.lower() if symbol else symbol),
                     ("code", code), ("hypothesis", hypothesis),
                     ("confirm_conditions", confirm_conditions),
                     ("refute_conditions", refute_conditions),
                     ("outcome", outcome)):
        if val is not None:
            fields.append(f"{col}=?")
            values.append(val)
    if status is not None:
        fields.append("status=?")
        values.append(_check_hypothesis_status(status))
    if evidence_refs is not None:
        fields.append("evidence_refs=?")
        values.append(json.dumps(_evidence_list(evidence_refs),
                                 ensure_ascii=False))
    if not fields:
        return get_hypothesis(hypothesis_id)
    fields.append("updated_at=?")
    values.append(int(ts if ts is not None else time.time()))
    with _lock:
        cur = _db().execute(
            f"UPDATE research_hypotheses SET {','.join(fields)}"
            " WHERE id=?", (*values, hypothesis_id))
        _db().commit()
        if not cur.rowcount:
            return None
    return get_hypothesis(hypothesis_id)


def delete_hypothesis(hypothesis_id):
    with _lock:
        cur = _db().execute(
            "DELETE FROM research_hypotheses WHERE id=?",
            (hypothesis_id,))
        _db().commit()
        return cur.rowcount > 0


# ---- price alerts (turn32 merge; remind only, never place orders) ----

_ALERT_COLS = ("id,symbol,code,name,direction,price,note,active,"
               "triggered_at,triggered_price,created_at,"
               "trigger_mode,triggered_snapshot_id,triggered_quote_time")


def _alert_row(r):
    return {"id": r[0], "symbol": r[1], "code": r[2], "name": r[3],
            "direction": r[4], "price": r[5], "note": r[6] or "",
            "active": bool(r[7]), "triggered_at": r[8],
            "triggered_price": r[9], "created_at": r[10],
            "trigger_mode": (r[11] if len(r) > 11 else None) or "touch",
            "triggered_snapshot_id": r[12] if len(r) > 12 else None,
            "triggered_quote_time": r[13] if len(r) > 13 else None}


def add_price_alert(symbol, code, name, direction, price, note="", trigger_mode="touch"):
    with _lock:
        cur = _db().execute(
            "INSERT INTO price_alerts(symbol,code,name,direction,price,"
            "note,active,triggered_at,triggered_price,created_at,"
            "trigger_mode) VALUES(?,?,?,?,?,?,1,NULL,NULL,?,?)",
            (symbol, code, name or "", direction, float(price),
             (note or "")[:200], int(time.time()),
             trigger_mode if trigger_mode in ("touch", "cross")
             else "touch"))
        _db().commit()
        row = _db().execute(
            f"SELECT {_ALERT_COLS} FROM price_alerts WHERE id=?",
            (cur.lastrowid,)).fetchone()
    return _alert_row(row)


def list_price_alerts(include_triggered=True, symbol=""):
    sql = f"SELECT {_ALERT_COLS} FROM price_alerts WHERE 1=1"
    args = []
    if not include_triggered:
        sql += " AND triggered_at IS NULL"
    if symbol:
        sql += " AND symbol=?"
        args.append(symbol)
    sql += " ORDER BY id DESC"
    with _read_guard():
        rows = _rdb().execute(sql, args).fetchall()
    return [_alert_row(r) for r in rows]


def delete_price_alert(alert_id):
    with _lock:
        cur = _db().execute("DELETE FROM price_alerts WHERE id=?",
                            (alert_id,))
        _db().commit()
        return cur.rowcount > 0


def mark_alert_triggered(alert_id, ts, price, snapshot_id=None,
                         quote_time=None):
    """Record first trigger only; returns True if this call triggered."""
    with _lock:
        cur = _db().execute(
            "UPDATE price_alerts SET triggered_at=?, triggered_price=?,"
            " triggered_snapshot_id=?, triggered_quote_time=?"
            " WHERE id=? AND triggered_at IS NULL AND active=1",
            (int(ts), float(price), snapshot_id, quote_time, alert_id))
        _db().commit()
        return cur.rowcount > 0


def triggered_alerts_since(since_ts):
    with _read_guard():
        rows = _rdb().execute(
            f"SELECT {_ALERT_COLS} FROM price_alerts"
            " WHERE triggered_at IS NOT NULL AND triggered_at>=?"
            " ORDER BY triggered_at DESC", (int(since_ts),)).fetchall()
    return [_alert_row(r) for r in rows]


def recent_events_since(table, since_ts, limit=500):
    """Persisted anomaly/news payloads at/after since_ts, newest first.

    table is an internal constant (anomaly_events|news_events), never
    user input. Each item gains its row ts (news payloads lack one)."""
    assert table in ("anomaly_events", "news_events")
    with _read_guard():
        rows = _rdb().execute(
            f"SELECT ts,payload FROM {table} WHERE ts>=?"
            " ORDER BY ts DESC, id DESC LIMIT ?",
            (int(since_ts), limit)).fetchall()
    out = []
    for ts, payload in rows:
        item = json.loads(payload)
        item.setdefault("ts", ts)
        out.append(item)
    return out


def table_counts():
    """Row counts for selftest; missing tables report -1."""
    names = ("minute_aggregates", "anomaly_events", "news_events",
             "source_health", "notes", "symbol_cache", "watchlist",
             "price_alerts", "picks_snapshots", "research_hypotheses",
             "evidence_archive", "collector_rounds")
    out = {}
    with _read_guard():
        for name in names:
            try:
                out[name] = _rdb().execute(
                    f"SELECT COUNT(*) FROM {name}").fetchone()[0]
            except sqlite3.Error:
                logger.exception("table_counts failed for %s", name)
                out[name] = -1
    return out


# ---- retention pruning (Phase 3 TTL governance) ----

def prune_expired(now_ts=None, anomaly_days=None, news_days=None,
                  collector_rounds_days=None):
    """Delete event rows past their retention window.

    Defaults come from config (GUANLAN_ANOMALY_RETENTION_DAYS /
    GUANLAN_NEWS_RETENTION_DAYS /
    GUANLAN_COLLECTOR_ROUNDS_RETENTION_DAYS, 90 each); a value <= 0
    disables pruning for that table. Returns {table: deleted}.
    Only the three high-volume append-only tables are pruned;
    picks/evidence/notes/watchlist are research records and are
    never auto-deleted."""
    from . import config as app_config
    now = int(now_ts if now_ts is not None else time.time())
    windows = (
        ("anomaly_events", "ts",
         app_config.ANOMALY_RETENTION_DAYS
         if anomaly_days is None else anomaly_days),
        ("news_events", "ts",
         app_config.NEWS_RETENTION_DAYS
         if news_days is None else news_days),
    )
    deleted = {}
    with _lock:
        for table, col, days in windows:
            if days and int(days) > 0:
                cur = _db().execute(
                    f"DELETE FROM {table} WHERE {col}<?",
                    (now - int(days) * 86400,))
                deleted[table] = cur.rowcount
            else:
                deleted[table] = 0
        days = (app_config.COLLECTOR_ROUNDS_RETENTION_DAYS
                if collector_rounds_days is None
                else collector_rounds_days)
        if days and int(days) > 0:
            from datetime import datetime, timedelta
            from zoneinfo import ZoneInfo
            cutoff = (datetime.fromtimestamp(
                now, ZoneInfo("Asia/Shanghai"))
                - timedelta(days=int(days))).date().isoformat()
            cur = _db().execute(
                "DELETE FROM collector_rounds WHERE date<?", (cutoff,))
            deleted["collector_rounds"] = cur.rowcount
        else:
            deleted["collector_rounds"] = 0
        _db().commit()
    if any(deleted.values()):
        logger.info("retention prune deleted %s", deleted)
    return deleted


# ---- online backup / restore (SQLite backup API) ----

REQUIRED_TABLES = {"minute_aggregates", "anomaly_events", "news_events",
                   "source_health", "notes", "symbol_cache"}


def _restore_max_bytes(max_bytes=None):
    if max_bytes is not None:
        return int(max_bytes)
    from . import config as app_config
    return int(app_config.RESTORE_MAX_BYTES)



def make_restore_temp(prefix="guanlan-restore-"):
    """备份临时文件放在现库同目录：大备份不挤系统临时目录
    （可能是小 tmpfs），且与数据卷同盘。返回 (fd, path)。"""
    directory = (os.path.dirname(os.path.abspath(_db_path))
                 if _db_path else None)
    return tempfile.mkstemp(prefix=prefix, suffix=".db", dir=directory)


def unlink_db_temp(path):
    """删除临时库及其 wal/shm/journal 副文件。"""
    for candidate in (path, path + "-wal", path + "-shm",
                      path + "-journal"):
        if os.path.exists(candidate):
            os.unlink(candidate)


def export_backup_file():
    """Consistent online backup written to a temp file.

    返回临时文件路径，调用方读完后负责删除。大备份不整文件
    读进内存，下载时按块输出。"""
    fd, tmp = make_restore_temp(prefix="guanlan-backup-")
    os.close(fd)
    try:
        with _lock:
            dest = sqlite3.connect(tmp)
            try:
                _db().backup(dest)
            finally:
                dest.close()
    except Exception:
        unlink_db_temp(tmp)
        raise
    return tmp


def export_backup_bytes():
    """Consistent online backup of the live DB as bytes.

    兼容旧调用；大备份请走 export_backup_file 分块下载。"""
    tmp = export_backup_file()
    try:
        with open(tmp, "rb") as f:
            return f.read()
    finally:
        unlink_db_temp(tmp)


def _backup_content_error(exc):
    """SQLite 内容损坏 -> ValueError（接口 400）；磁盘/权限等
    服务端问题原样抛出（接口 500），不一概捕获。"""
    msg = str(exc).lower()
    server_markers = ("disk", "permission", "unable to open",
                      "readonly", "read-only", "no space",
                      "i/o error", "locked", "busy")
    if isinstance(exc, sqlite3.OperationalError) and any(
            m in msg for m in server_markers):
        return exc
    return ValueError(f"corrupt backup: {exc}")


def validate_backup_file(path, max_bytes=None):
    """Return table set if the file is a healthy guanlan DB.

    按路径校验，不整文件读进内存。不可信文件只读打开且
    trusted_schema=OFF，触发器/视图/虚拟表一律拒绝——真备份
    里没有这些，触发器会在恢复后在现库里执行。"""
    cap = _restore_max_bytes(max_bytes)
    size = os.path.getsize(path)
    if cap > 0 and size > cap:
        raise ValueError(
            f"backup too large: {size} bytes > cap {cap}")
    with open(path, "rb") as f:
        header = f.read(16)
    if header != b"SQLite format 3\x00":
        raise ValueError("not a SQLite database file")
    uri = ("file:" + urllib.parse.quote(os.path.abspath(path))
           + "?mode=ro")
    conn = sqlite3.connect(uri, uri=True)
    try:
        conn.execute("PRAGMA trusted_schema=OFF")
        conn.execute("PRAGMA query_only=ON")
        try:
            bad = conn.execute(
                "SELECT type,name FROM sqlite_master"
                " WHERE type IN ('trigger','view')"
                " OR (type='table' AND sql LIKE 'CREATE VIRTUAL%')"
            ).fetchall()
            if bad:
                raise ValueError(
                    "backup contains forbidden schema objects: "
                    + ", ".join(f"{k}:{n}" for k, n in bad))
            row = conn.execute("PRAGMA integrity_check").fetchone()
            ok = row[0] if row else "no result"
            if ok != "ok":
                raise ValueError(f"integrity_check failed: {ok}")
            tables = {r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
        except sqlite3.DatabaseError as exc:
            raise _backup_content_error(exc) from exc
    finally:
        conn.close()
    missing = REQUIRED_TABLES - tables
    if missing:
        raise ValueError(f"missing tables: {sorted(missing)}")
    return tables


def validate_backup_bytes(data, max_bytes=None):
    """兼容旧调用的 bytes 版校验；大文件请走 validate_backup_file。"""
    cap = _restore_max_bytes(max_bytes)
    if cap > 0 and len(data) > cap:
        raise ValueError(
            f"backup too large: {len(data)} bytes > cap {cap}")
    fd, tmp = make_restore_temp()
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        return validate_backup_file(tmp, max_bytes=0)
    finally:
        unlink_db_temp(tmp)


def restore_backup_file(path, max_bytes=None):
    """按路径恢复：先校验，再用 SQLite Backup API 把源的逻辑
    快照复制到临时文件（源仍有 WAL 时已提交记录也在快照里，
    只复制主文件会静默丢 WAL 中的记录），迁移并复验，留
    回滚副本后在锁内交换。交换前任何失败都不动现库，临时
    文件一律回收。原文件不被修改。"""
    validate_backup_file(path, max_bytes=max_bytes)
    fd, tmp = make_restore_temp()
    rollback_path = None
    try:
        os.close(fd)
        src = sqlite3.connect(
            "file:" + urllib.parse.quote(os.path.abspath(path))
            + "?mode=ro", uri=True)
        try:
            src.execute("PRAGMA trusted_schema=OFF")
            dest = sqlite3.connect(tmp)
            try:
                src.backup(dest)
            finally:
                dest.close()
        except sqlite3.DatabaseError as exc:
            raise _backup_content_error(exc) from exc
        finally:
            src.close()
        run_migrations(tmp)  # migrate temp copy, not the live DB
        # Internal migrated copy: already size-capped on entry;
        # migrations may add index pages past the upload cap.
        validate_backup_file(tmp, max_bytes=0)
        with _lock:
            # Rollback snapshot of current DB before swapping.
            if _db_path:
                rollback_path = _db_path + ".rollback"
                dest = sqlite3.connect(rollback_path)
                try:
                    _db().backup(dest)
                finally:
                    dest.close()
            src = sqlite3.connect(
                "file:" + urllib.parse.quote(os.path.abspath(tmp))
                + "?mode=ro", uri=True)
            try:
                src.execute("PRAGMA trusted_schema=OFF")
                src.backup(_db())
            finally:
                src.close()
            _apply_pragmas(_db())
            _db().commit()
    except Exception:
        logger.warning("restore failed, live DB preserved", exc_info=True)
        raise
    finally:
        unlink_db_temp(tmp)
    return {"rollback_path": rollback_path}


def restore_backup_bytes(data, max_bytes=None):
    """兼容旧调用的 bytes 版恢复；大文件请走 restore_backup_file。"""
    cap = _restore_max_bytes(max_bytes)
    if cap > 0 and len(data) > cap:
        raise ValueError(
            f"backup too large: {len(data)} bytes > cap {cap}")
    fd, tmp = make_restore_temp()
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        return restore_backup_file(tmp, max_bytes=0)
    finally:
        unlink_db_temp(tmp)


# ---- knowledge-base book imports (versioned index + citations) ----

def kb_index_version():
    return int(load_state("kb_index_version", 0) or 0)


def kb_import_document(title, filename, fmt, content_hash, chunks):
    """Store an imported document; re-import of the same title bumps
    its version and replaces chunks. Returns document dict."""
    from .services.kb_import import index_terms
    index_version = kb_index_version() + 1  # before lock: no re-entry
    with _lock:
        row = _db().execute(
            "SELECT id,version FROM kb_documents WHERE title=?",
            (title,)).fetchone()
        version = (row[1] + 1) if row else 1
        if row:
            doc_id = row[0]
            _db().execute(
                "DELETE FROM kb_index_terms WHERE chunk_id IN"
                " (SELECT id FROM kb_chunks WHERE document_id=?)",
                (doc_id,))
            _db().execute("DELETE FROM kb_chunks WHERE document_id=?",
                          (doc_id,))
            _db().execute(
                "UPDATE kb_documents SET filename=?,format=?,"
                "content_hash=?,version=?,index_version=?,"
                "chunk_count=?,imported_at=? WHERE id=?",
                (filename, fmt, content_hash, version, index_version,
                 len(chunks), int(time.time()), doc_id))
        else:
            cur = _db().execute(
                "INSERT INTO kb_documents(title,filename,format,"
                "content_hash,version,index_version,chunk_count,"
                "imported_at) VALUES(?,?,?,?,?,?,?,?)",
                (title, filename, fmt, content_hash, version,
                 index_version, len(chunks), int(time.time())))
            doc_id = cur.lastrowid
        for seq, chunk in enumerate(chunks):
            cur = _db().execute(
                "INSERT INTO kb_chunks(document_id,seq,page,chapter,"
                "text,doc_version,index_version) VALUES(?,?,?,?,?,?,?)",
                (doc_id, seq, chunk.get("page"), chunk.get("chapter", ""),
                 chunk["text"], version, index_version))
            chunk_id = cur.lastrowid
            _db().executemany(
                "INSERT OR IGNORE INTO kb_index_terms VALUES(?,?,?)",
                [(t, chunk_id, index_version)
                 for t in index_terms(chunk["text"])])
        _db().commit()
    save_state("kb_index_version", index_version)
    return {"id": doc_id, "title": title, "filename": filename,
            "format": fmt, "version": version,
            "index_version": index_version,
            "chunk_count": len(chunks)}


def kb_documents():
    with _read_guard():
        rows = _rdb().execute(
            "SELECT id,title,filename,format,version,index_version,"
            "chunk_count,imported_at FROM kb_documents ORDER BY id"
        ).fetchall()
    return [{"id": r[0], "title": r[1], "filename": r[2],
             "format": r[3], "version": r[4], "index_version": r[5],
             "chunk_count": r[6], "imported_at": r[7]} for r in rows]


def kb_search_imported(q, limit=20):
    """Imported-chunk search with page/chapter citations."""
    if not q:
        return []
    with _read_guard():
        rows = _rdb().execute(
            "SELECT c.id,c.page,c.chapter,c.text,c.doc_version,"
            "c.index_version,d.title FROM kb_chunks c"
            " JOIN kb_documents d ON d.id=c.document_id"
            " WHERE c.text LIKE ? ORDER BY c.id LIMIT ?",
            (f"%{q}%", limit)).fetchall()
    return [{"id": f"import-{r[0]}", "category": "imported",
             "title": r[6], "subject": "导入文档",
             "core": r[3][:300], "rules": [], "scenarios": "",
             "pitfalls": "", "system_mapping": "", "tags": ["导入"],
             "version": r[4], "index_version": r[5],
             "citation": {"document": r[6], "page": r[1],
                          "chapter": r[2] or "", "chunk_id": r[0],
                          "doc_version": r[4],
                          "index_version": r[5]}}
            for r in rows]


def kb_match_imported(text, limit=3, min_overlap=3):
    """Imported chunks matching free text (e.g. a stock's news).

    Overlap is counted on the inverted index terms (CJK bigrams +
    latin words) shared between the text and a chunk; a chunk needs
    at least `min_overlap` shared terms (a 4-char keyword such as
    趋势跟踪 contributes 3 bigrams) so single common bigrams do not
    drag unrelated chapters into a report. Returns the same shape
    as kb_search_imported plus match_overlap, best first."""
    from .services.kb_import import index_terms
    terms = sorted(index_terms(text or ""))
    if not terms:
        return []
    placeholders = ",".join("?" * len(terms))
    with _read_guard():
        rows = _rdb().execute(
            "SELECT c.id,c.page,c.chapter,c.text,c.doc_version,"
            "c.index_version,d.title,COUNT(DISTINCT t.term) AS overlap"
            " FROM kb_index_terms t"
            " JOIN kb_chunks c ON c.id=t.chunk_id"
            " JOIN kb_documents d ON d.id=c.document_id"
            f" WHERE t.term IN ({placeholders})"
            " GROUP BY c.id HAVING overlap>=?"
            " ORDER BY overlap DESC, c.id LIMIT ?",
            (*terms, int(min_overlap), int(limit))).fetchall()
    return [{"id": f"import-{r[0]}", "category": "imported",
             "title": r[6], "subject": "导入文档",
             "core": r[3][:300], "rules": [], "scenarios": "",
             "pitfalls": "", "system_mapping": "", "tags": ["导入"],
             "version": r[4], "index_version": r[5],
             "match_overlap": r[7],
             "citation": {"document": r[6], "page": r[1],
                          "chapter": r[2] or "", "chunk_id": r[0],
                          "doc_version": r[4],
                          "index_version": r[5]}}
            for r in rows]


def kb_rebuild_index():
    """Rebuild inverted index from chunks; bumps index version."""
    from .services.kb_import import index_terms
    index_version = kb_index_version() + 1
    with _lock:
        rows = _db().execute("SELECT id,text FROM kb_chunks").fetchall()
        _db().execute("DELETE FROM kb_index_terms")
        for chunk_id, text in rows:
            _db().executemany(
                "INSERT OR IGNORE INTO kb_index_terms VALUES(?,?,?)",
                [(t, chunk_id, index_version)
                 for t in index_terms(text)])
            _db().execute(
                "UPDATE kb_chunks SET index_version=? WHERE id=?",
                (index_version, chunk_id))
        _db().execute("UPDATE kb_documents SET index_version=?",
                      (index_version,))
        _db().commit()
    save_state("kb_index_version", index_version)
    return {"index_version": index_version, "chunks": len(rows)}


# ---- research evidence archive (provenance per report/board) ----

def save_evidence_archive(kind, symbol, research_as_of, snapshot_id,
                          score_version, config_version, evidence_hash,
                          payload):
    """Archive one evidence record, deduped by (symbol,
    evidence_hash): re-viewing the same report returns the existing
    archive_id instead of inserting another copy (unique index from
    migration 0011; the SELECT fallback also covers pre-0011 DBs
    where INSERT OR IGNORE has no unique index to bite on)."""
    symbol = symbol or ""
    with _lock:
        row = _db().execute(
            "SELECT id FROM evidence_archive"
            " WHERE symbol=? AND evidence_hash=? ORDER BY id LIMIT 1",
            (symbol, evidence_hash)).fetchone()
        if row:
            return row[0]
        cur = _db().execute(
            "INSERT OR IGNORE INTO evidence_archive(kind,symbol,"
            "research_as_of,snapshot_id,score_version,config_version,"
            "evidence_hash,payload,created_at)"
            " VALUES(?,?,?,?,?,?,?,?,?)",
            (kind, symbol, research_as_of, snapshot_id, score_version,
             config_version, evidence_hash,
             json.dumps(payload, ensure_ascii=False, default=str),
             int(time.time())))
        _db().commit()
        if cur.lastrowid:
            return cur.lastrowid
        row = _db().execute(
            "SELECT id FROM evidence_archive"
            " WHERE symbol=? AND evidence_hash=? ORDER BY id LIMIT 1",
            (symbol, evidence_hash)).fetchone()
        return row[0] if row else None


def _archive_row(r, with_payload=True):
    out = {"archive_id": r[0], "kind": r[1], "symbol": r[2],
           "research_as_of": r[3], "snapshot_id": r[4],
           "score_version": r[5], "config_version": r[6],
           "evidence_hash": r[7], "created_at": r[9]}
    if with_payload:
        out["payload"] = json.loads(r[8] or "null")
    return out


_ARCHIVE_COLS = ("id,kind,symbol,research_as_of,snapshot_id,"
                 "score_version,config_version,evidence_hash,payload,"
                 "created_at")


def get_evidence_archive(archive_id):
    with _read_guard():
        row = _rdb().execute(
            f"SELECT {_ARCHIVE_COLS} FROM evidence_archive WHERE id=?",
            (archive_id,)).fetchone()
    return _archive_row(row) if row else None


def list_evidence_archive(symbol="", kind="", limit=50):
    sql = f"SELECT {_ARCHIVE_COLS} FROM evidence_archive WHERE 1=1"
    args = []
    if symbol:
        sql += " AND symbol=?"
        args.append(symbol)
    if kind:
        sql += " AND kind=?"
        args.append(kind)
    sql += " ORDER BY id DESC LIMIT ?"
    args.append(max(1, min(int(limit), 200)))
    with _read_guard():
        rows = _rdb().execute(sql, args).fetchall()
    return [_archive_row(r, with_payload=False) for r in rows]


# ---- collector round metrics (full-day intraday acceptance) ----

_ROUND_COLS = ("date", "started_at", "finished_at", "ok",
               "source_path", "fallback_reason", "received",
               "expected", "quote_time", "collected_at",
               "quote_lag_secs", "duration_ms", "trading_phase",
               "error")


def save_collector_round(record):
    """Persist one market-collection attempt for acceptance audit."""
    values = []
    for col in _ROUND_COLS:
        value = (record or {}).get(col)
        if col == "ok":
            value = 1 if value else 0
        values.append(value)
    with _lock:
        cur = _db().execute(
            f"INSERT INTO collector_rounds({','.join(_ROUND_COLS)})"
            f" VALUES({','.join('?' * len(_ROUND_COLS))})", values)
        _db().commit()
        return cur.lastrowid


def list_collector_rounds(date):
    with _read_guard():
        rows = _rdb().execute(
            f"SELECT id,{','.join(_ROUND_COLS)} FROM collector_rounds"
            " WHERE date=? ORDER BY started_at, id",
            (str(date)[:10],)).fetchall()
    out = []
    for r in rows:
        row = {"id": r[0]}
        row.update(dict(zip(_ROUND_COLS, r[1:])))
        row["ok"] = bool(row["ok"])
        out.append(row)
    return out


def save_acceptance_report(date, generated_at, payload, content_hash):
    """Upsert one daily acceptance report (regeneration after close
    replaces the same date; rounds remain the source of truth)."""
    with _lock:
        _db().execute(
            "INSERT INTO acceptance_reports"
            "(date,generated_at,payload,content_hash) VALUES(?,?,?,?)"
            " ON CONFLICT(date) DO UPDATE SET"
            " generated_at=excluded.generated_at,"
            " payload=excluded.payload,"
            " content_hash=excluded.content_hash",
            (str(date)[:10], generated_at,
             json.dumps(payload, ensure_ascii=False, default=str),
             content_hash))
        _db().commit()


def get_acceptance_report(date):
    with _read_guard():
        row = _rdb().execute(
            "SELECT date,generated_at,payload,content_hash"
            " FROM acceptance_reports WHERE date=?",
            (str(date)[:10],)).fetchone()
    if not row:
        return None
    return {"date": row[0], "generated_at": row[1],
            "payload": json.loads(row[2] or "{}"),
            "content_hash": row[3]}


def sample_progress():
    """Counts for the 20+ trading-day out-of-sample accumulation."""
    with _read_guard():
        picks = _rdb().execute(
            "SELECT COUNT(DISTINCT date) FROM picks_snapshots"
        ).fetchone()[0]
        sentiment = _rdb().execute(
            "SELECT COUNT(DISTINCT date) FROM sentiment_daily"
        ).fetchone()[0]
        closed = _rdb().execute(
            "SELECT COUNT(*) FROM positions"
            " WHERE COALESCE(status,'open')='closed'"
        ).fetchone()[0]
        overlap = _rdb().execute(
            "SELECT COUNT(*) FROM"
            " (SELECT DISTINCT date FROM picks_snapshots) p"
            " JOIN (SELECT DISTINCT date FROM sentiment_daily) s"
            " ON s.date = p.date"
        ).fetchone()[0]
    return {"picks_snapshot_days": picks,
            "sentiment_days": sentiment,
            "overlap_days": overlap,
            "closed_positions": closed}


# ---- locked daily briefings (09:10 / 15:10, hash-verified) ----

def save_briefing(date, kind, generated_at, payload, content_hash,
                  pushed=False):
    """Insert one briefing; UNIQUE(date, kind) keeps the scheduler
    idempotent. Returns the row id, or None when that day's
    briefing already exists (already generated/locked)."""
    with _lock:
        cur = _db().execute(
            "INSERT OR IGNORE INTO briefings"
            "(date,kind,generated_at,payload,content_hash,pushed)"
            " VALUES(?,?,?,?,?,?)",
            (str(date)[:10], kind, generated_at,
             json.dumps(payload, ensure_ascii=False, default=str),
             content_hash, 1 if pushed else 0))
        _db().commit()
        # INSERT OR IGNORE leaves lastrowid stale on conflict;
        # rowcount is the reliable inserted-or-not signal.
        return cur.lastrowid if cur.rowcount else None


def _briefing_row(r, with_payload=True):
    out = {"id": r[0], "date": r[1], "kind": r[2],
           "generated_at": r[3], "content_hash": r[5],
           "pushed": bool(r[6])}
    if with_payload:
        out["payload"] = json.loads(r[4] or "null")
    return out


_BRIEFING_COLS = "id,date,kind,generated_at,payload,content_hash,pushed"


def get_briefing(briefing_id):
    with _read_guard():
        row = _rdb().execute(
            f"SELECT {_BRIEFING_COLS} FROM briefings WHERE id=?",
            (briefing_id,)).fetchone()
    return _briefing_row(row) if row else None


def get_briefing_by_day(date, kind):
    with _read_guard():
        row = _rdb().execute(
            f"SELECT {_BRIEFING_COLS} FROM briefings"
            " WHERE date=? AND kind=?",
            (str(date)[:10], kind)).fetchone()
    return _briefing_row(row) if row else None


def list_briefings(limit=30):
    with _read_guard():
        rows = _rdb().execute(
            f"SELECT {_BRIEFING_COLS} FROM briefings"
            " ORDER BY date DESC, kind LIMIT ?",
            (max(1, min(int(limit), 200)),)).fetchall()
    return [_briefing_row(r, with_payload=False) for r in rows]


def mark_briefing_pushed(briefing_id):
    with _lock:
        _db().execute("UPDATE briefings SET pushed=1 WHERE id=?",
                      (briefing_id,))
        _db().commit()


# ---- manual positions (trading-discipline engine, no broker link) ----

_POSITION_FIELDS = [
    "id", "symbol", "code", "name", "shares", "cost", "stop_loss",
    "note", "alert_state", "created_at", "updated_at", "industry",
    "take_profit_pct", "take_profit_price", "trailing_activate_pct",
    "trailing_drawdown_pct", "peak_price", "plan_reason",
    "plan_hold_days", "plan_position_pct", "plan_invalidation",
    "plan_source", "plan_score", "plan_breakdown", "status",
    "closed_at", "close_price", "close_reason", "realized_pnl",
    "realized_pct"]
_POSITION_COLS = ",".join(_POSITION_FIELDS)


def _position_row(r):
    out = dict(zip(_POSITION_FIELDS, r))
    out["name"] = out.get("name") or ""
    out["note"] = out.get("note") or ""
    out["alert_state"] = out.get("alert_state") or ""
    out["status"] = out.get("status") or "open"
    try:
        out["plan_breakdown"] = json.loads(out.get("plan_breakdown") or "null")
    except (TypeError, ValueError):
        out["plan_breakdown"] = None
    return out


def list_positions(status=None):
    clause = ""
    params = ()
    if status in ("open", "closed"):
        clause = " WHERE COALESCE(status,'open')=?"
        params = (status,)
    with _read_guard():
        rows = _rdb().execute(
            f"SELECT {_POSITION_COLS} FROM positions{clause} ORDER BY id",
            params).fetchall()
    return [_position_row(r) for r in rows]


_POSITION_PLAN_FIELDS = {
    "industry", "take_profit_pct", "take_profit_price",
    "trailing_activate_pct", "trailing_drawdown_pct", "peak_price",
    "plan_reason", "plan_hold_days", "plan_position_pct",
    "plan_invalidation", "plan_source", "plan_score", "plan_breakdown"}


def _plan_values(fields):
    out = {}
    for key, value in (fields or {}).items():
        if key not in _POSITION_PLAN_FIELDS:
            continue
        out[key] = (json.dumps(value, ensure_ascii=False)
                    if key == "plan_breakdown" and value is not None
                    else value)
    return out


def add_position(symbol, code, name, shares, cost, stop_loss=None,
                 note="", plan=None):
    now = int(time.time())
    extra = _plan_values(plan)
    cols = ["symbol", "code", "name", "shares", "cost", "stop_loss",
            "note", "alert_state", "created_at", "updated_at", "status",
            *extra]
    vals = [symbol, code, name or "", float(shares), float(cost),
            stop_loss, note or "", "", now, now, "open", *extra.values()]
    with _lock:
        cur = _db().execute(
            f"INSERT INTO positions({','.join(cols)})"
            f" VALUES({','.join('?' * len(cols))})", vals)
        _db().commit()
        row = _db().execute(
            f"SELECT {_POSITION_COLS} FROM positions WHERE id=?",
            (cur.lastrowid,)).fetchone()
    return _position_row(row)


def update_position(position_id, fields):
    allowed = {"name", "shares", "cost", "stop_loss", "note"}
    sets = {k: v for k, v in (fields or {}).items() if k in allowed}
    sets.update(_plan_values(fields))
    if not sets:
        return None
    sets["updated_at"] = int(time.time())
    clause = ",".join(f"{k}=?" for k in sets)
    with _lock:
        cur = _db().execute(
            f"UPDATE positions SET {clause} WHERE id=?",
            (*sets.values(), position_id))
        _db().commit()
        if not cur.rowcount:
            return None
        row = _db().execute(
            f"SELECT {_POSITION_COLS} FROM positions WHERE id=?",
            (position_id,)).fetchone()
    return _position_row(row)


def delete_position(position_id):
    with _lock:
        cur = _db().execute("DELETE FROM positions WHERE id=?",
                            (position_id,))
        _db().commit()
        return cur.rowcount > 0


def close_position(position_id, close_price, close_reason, closed_at):
    """Close an open manual position; realized PnL excludes fees."""
    with _lock:
        row = _db().execute(
            f"SELECT {_POSITION_COLS} FROM positions WHERE id=?",
            (position_id,)).fetchone()
        if not row:
            return None
        pos = _position_row(row)
        if pos.get("status") == "closed":
            return pos
        price = float(close_price)
        pnl = round((price - float(pos["cost"])) * float(pos["shares"]), 2)
        pct = (round((price / float(pos["cost"]) - 1) * 100, 2)
               if float(pos["cost"]) else None)
        _db().execute(
            "UPDATE positions SET status='closed',closed_at=?,"
            "close_price=?,close_reason=?,realized_pnl=?,realized_pct=?,"
            "updated_at=? WHERE id=?",
            (str(closed_at)[:10], price, close_reason or "", pnl, pct,
             int(time.time()), position_id))
        _db().commit()
        row = _db().execute(
            f"SELECT {_POSITION_COLS} FROM positions WHERE id=?",
            (position_id,)).fetchone()
    return _position_row(row)


def set_position_peak(position_id, peak_price):
    with _lock:
        _db().execute(
            "UPDATE positions SET peak_price=? WHERE id=? AND"
            " COALESCE(status,'open')='open'",
            (float(peak_price), position_id))
        _db().commit()


def set_position_alert_state(position_id, alert_state):
    with _lock:
        _db().execute(
            "UPDATE positions SET alert_state=? WHERE id=?",
            (alert_state or "", position_id))
        _db().commit()


# ---- pre-open auction snapshots ----

def save_auction_snapshot(date, captured_at, source, payload):
    with _lock:
        cur = _db().execute(
            "INSERT OR REPLACE INTO auction_snapshots"
            "(date,captured_at,source,payload) VALUES(?,?,?,?)",
            (str(date)[:10], captured_at, source,
             json.dumps(payload, ensure_ascii=False, default=str)))
        _db().commit()
        return cur.lastrowid


def latest_auction_snapshot(date=""):
    with _read_guard():
        if date:
            row = _rdb().execute(
                "SELECT date,captured_at,source,payload"
                " FROM auction_snapshots WHERE date=?"
                " ORDER BY captured_at DESC LIMIT 1",
                (str(date)[:10],)).fetchone()
        else:
            row = _rdb().execute(
                "SELECT date,captured_at,source,payload"
                " FROM auction_snapshots"
                " ORDER BY date DESC, captured_at DESC LIMIT 1"
            ).fetchone()
    if not row:
        return None
    return {"date": row[0], "captured_at": row[1], "source": row[2],
            "payload": json.loads(row[3] or "null")}


# ---- daily sentiment history ----

_SENTIMENT_COLS = ("date,limit_up,limit_down,broken_board,"
                   "broken_rate_pct,max_consecutive,up,down,flat,"
                   "total_amount,median_pct,temperature,"
                   "limit_up_codes,updated_at")


def _sentiment_row(r, with_codes=True):
    out = {"date": r[0], "limit_up": r[1], "limit_down": r[2],
           "broken_board": r[3], "broken_rate_pct": r[4],
           "max_consecutive": r[5], "up": r[6], "down": r[7],
           "flat": r[8], "total_amount": r[9], "median_pct": r[10],
           "temperature": r[11], "updated_at": r[13]}
    if with_codes:
        out["limit_up_codes"] = json.loads(r[12] or "[]")
    return out


def save_sentiment_daily(row):
    with _lock:
        _db().execute(
            f"INSERT OR REPLACE INTO sentiment_daily"
            f"({_SENTIMENT_COLS}) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (row["date"], row["limit_up"], row["limit_down"],
             row["broken_board"], row.get("broken_rate_pct"),
             row["max_consecutive"], row["up"], row["down"],
             row["flat"], row["total_amount"], row.get("median_pct"),
             row["temperature"],
             json.dumps(row.get("limit_up_codes") or []),
             row["updated_at"]))
        _db().commit()


def sentiment_history(days=60):
    with _read_guard():
        rows = _rdb().execute(
            f"SELECT {_SENTIMENT_COLS} FROM sentiment_daily"
            " ORDER BY date DESC LIMIT ?",
            (max(1, min(int(days), 500)),)).fetchall()
    return [_sentiment_row(r, with_codes=False)
            for r in reversed(rows)]


def sentiment_limit_codes_before(date, limit=30):
    with _read_guard():
        rows = _rdb().execute(
            "SELECT date,limit_up_codes FROM sentiment_daily"
            " WHERE date<? ORDER BY date DESC LIMIT ?",
            (str(date)[:10], max(1, min(int(limit), 60)))).fetchall()
    return [(r[0], json.loads(r[1] or "[]")) for r in rows]


def sentiment_rows_with_codes(days=60, before=None):
    """Sentiment rows including limit-up codes, oldest first."""
    clause = " WHERE date<?" if before else ""
    params = ((str(before)[:10],) if before else ()) + (
        max(1, min(int(days), 500)),)
    with _read_guard():
        rows = _rdb().execute(
            f"SELECT {_SENTIMENT_COLS} FROM sentiment_daily{clause}"
            " ORDER BY date DESC LIMIT ?", params).fetchall()
    return [_sentiment_row(r, with_codes=True) for r in reversed(rows)]


def latest_sentiment_row():
    rows = sentiment_rows_with_codes(days=1)
    return rows[-1] if rows else None


def news_since(ts, limit=3000, until=None):
    """Persisted news first seen in [ts, until), newest first.

    until 给定时先限首次可见窗口再截取，查询日之后的新闻
    不会挤掉当天证据。"""
    clause = " AND ts<?" if until is not None else ""
    params = [int(ts)]
    if until is not None:
        params.append(int(until))
    params.append(max(1, min(int(limit), 10000)))
    with _read_guard():
        rows = _rdb().execute(
            "SELECT payload FROM news_events WHERE ts>=?" + clause
            + " ORDER BY ts DESC LIMIT ?",
            params).fetchall()
    out = []
    for (payload,) in rows:
        try:
            out.append(json.loads(payload or "{}"))
        except ValueError:
            continue
    return out
