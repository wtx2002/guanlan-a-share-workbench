"""SQLite (WAL) storage, schema managed by Alembic migrations.

Persisted: 1-minute aggregates, anomaly/news events, source health,
symbol cache, notes, settings, app state (snapshot summary), alert
cooldowns and watchlist. The full 15-second quote snapshot itself stays
in memory (5581 stocks x 4/min would be millions of rows/day), but its
summary and all control state survive restarts.
"""
import json
import os
import sqlite3
import tempfile
import threading
import time

_lock = threading.Lock()
_conn = None
_db_path = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS minute_aggregates(
  minute TEXT PRIMARY KEY, up INTEGER, down INTEGER, flat INTEGER,
  total_amount REAL, median_pct REAL, stock_count INTEGER);
CREATE TABLE IF NOT EXISTS anomaly_events(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER, kind TEXT, code TEXT,
  name TEXT, payload TEXT);
CREATE TABLE IF NOT EXISTS news_events(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER, source TEXT,
  score INTEGER, text TEXT, payload TEXT, hash TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS source_health(
  source TEXT PRIMARY KEY, ok INTEGER, last_success INTEGER,
  last_error TEXT, latency_ms INTEGER);
CREATE TABLE IF NOT EXISTS notes(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER, title TEXT,
  body TEXT, tags TEXT);
CREATE TABLE IF NOT EXISTS symbol_cache(
  symbol TEXT PRIMARY KEY, code TEXT, name TEXT, updated_at INTEGER);
CREATE TABLE IF NOT EXISTS settings(
  key TEXT PRIMARY KEY, value TEXT, updated_at INTEGER);
CREATE TABLE IF NOT EXISTS app_state(
  key TEXT PRIMARY KEY, value TEXT, updated_at INTEGER);
CREATE TABLE IF NOT EXISTS alert_cooldowns(
  key TEXT PRIMARY KEY, ts INTEGER);
CREATE TABLE IF NOT EXISTS watchlist(
  symbol TEXT PRIMARY KEY, code TEXT, name TEXT, added_at INTEGER);
CREATE TABLE IF NOT EXISTS picks_snapshots(
  id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT, board TEXT,
  payload TEXT, created_at INTEGER, UNIQUE(date, board));
CREATE TABLE IF NOT EXISTS price_alerts(
  id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT, code TEXT,
  name TEXT, direction TEXT, price REAL, note TEXT,
  active INTEGER DEFAULT 1, triggered_at INTEGER,
  triggered_price REAL, created_at INTEGER);
"""


def run_migrations(path):
    """Alembic upgrade head. Safe on pre-Alembic DBs (IF NOT EXISTS DDL)."""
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


def init_db(path):
    global _conn, _db_path
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    run_migrations(path)
    _conn = sqlite3.connect(path, check_same_thread=False)
    _conn.execute("PRAGMA journal_mode=WAL")
    _conn.executescript(SCHEMA)  # no-op safety net if migrations lag
    _conn.commit()
    _db_path = path
    return _conn


def _db():
    if _conn is None:
        raise RuntimeError("database not initialised")
    return _conn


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


def save_news(ts, item):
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
    with _lock:
        rows = _db().execute(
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
    with _lock:
        rows = _db().execute(
            f"SELECT payload FROM {table} ORDER BY id DESC LIMIT ?",
            (limit,)).fetchall()
    return [json.loads(r[0]) for r in rows]


def health_rows():
    with _lock:
        rows = _db().execute(
            "SELECT source,ok,last_success,last_error,latency_ms"
            " FROM source_health").fetchall()
    return [{"source": r[0], "ok": bool(r[1]), "last_success": r[2],
             "last_error": r[3], "latency_ms": r[4]} for r in rows]


def list_notes(limit=100, symbol=""):
    with _lock:
        if symbol:
            rows = _db().execute(
                "SELECT id,ts,title,body,tags,symbol FROM notes"
                " WHERE symbol=? ORDER BY id DESC LIMIT ?",
                (symbol, limit)).fetchall()
        else:
            rows = _db().execute(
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
    with _lock:
        row = _db().execute("SELECT value FROM settings WHERE key=?",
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
    with _lock:
        rows = _db().execute("SELECT key,value FROM settings").fetchall()
    return {k: json.loads(v) for k, v in rows}


def save_state(key, value):
    with _lock:
        _db().execute(
            "INSERT INTO app_state VALUES(?,?,?) ON CONFLICT(key) DO UPDATE"
            " SET value=excluded.value, updated_at=excluded.updated_at",
            (key, json.dumps(value, ensure_ascii=False), int(time.time())))
        _db().commit()


def load_state(key, default=None):
    with _lock:
        row = _db().execute("SELECT value FROM app_state WHERE key=?",
                            (key,)).fetchone()
    return json.loads(row[0]) if row else default


def load_cooldowns():
    with _lock:
        rows = _db().execute("SELECT key,ts FROM alert_cooldowns").fetchall()
    return {k: ts for k, ts in rows}


def save_cooldowns(alerts):
    with _lock:
        _db().executemany(
            "INSERT INTO alert_cooldowns VALUES(?,?) ON CONFLICT(key)"
            " DO UPDATE SET ts=excluded.ts",
            [(k, int(v)) for k, v in alerts.items()])
        _db().commit()


def list_watchlist():
    with _lock:
        rows = _db().execute(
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
    with _lock:
        rows = _db().execute(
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
    with _lock:
        rows = _db().execute(sql, args).fetchall()
    out = []
    for rid, ts, payload in rows:
        item = json.loads(payload)
        item.setdefault("ts", ts)
        item["id"] = rid
        out.append(item)
    return out


def anomaly_days(limit=30):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    with _lock:
        rows = _db().execute("SELECT ts FROM anomaly_events").fetchall()
    counts = {}
    for (ts,) in rows:
        day = datetime.fromtimestamp(
            ts, ZoneInfo("Asia/Shanghai")).date().isoformat()
        counts[day] = counts.get(day, 0) + 1
    return [{"date": d, "count": counts[d]}
            for d in sorted(counts, reverse=True)[:limit]]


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
    top = lambda b: sorted(b.values(), key=lambda r: -r["count"])[:15]
    return {"date": date or None, "total": len(items), "by_kind": by_kind,
            "top_stocks": top(stocks), "top_sectors": top(sectors)}


def save_picks_snapshot(date, board, items):
    with _lock:
        _db().execute(
            "INSERT INTO picks_snapshots(date,board,payload,created_at)"
            " VALUES(?,?,?,?) ON CONFLICT(date,board) DO UPDATE SET"
            " payload=excluded.payload, created_at=excluded.created_at",
            (date, board, json.dumps(items, ensure_ascii=False),
             int(time.time())))
        _db().commit()


def picks_dates(limit=60):
    with _lock:
        rows = _db().execute(
            "SELECT DISTINCT date FROM picks_snapshots"
            " ORDER BY date DESC LIMIT ?", (limit,)).fetchall()
    return [r[0] for r in rows]


def get_picks_snapshot(date, board):
    with _lock:
        row = _db().execute(
            "SELECT payload FROM picks_snapshots WHERE date=? AND board=?",
            (date, board)).fetchone()
    return json.loads(row[0]) if row else None


# ---- price alerts (turn32 merge; remind only, never place orders) ----

_ALERT_COLS = ("id,symbol,code,name,direction,price,note,active,"
               "triggered_at,triggered_price,created_at")


def _alert_row(r):
    return {"id": r[0], "symbol": r[1], "code": r[2], "name": r[3],
            "direction": r[4], "price": r[5], "note": r[6] or "",
            "active": bool(r[7]), "triggered_at": r[8],
            "triggered_price": r[9], "created_at": r[10]}


def add_price_alert(symbol, code, name, direction, price, note=""):
    with _lock:
        cur = _db().execute(
            "INSERT INTO price_alerts(symbol,code,name,direction,price,"
            "note,active,triggered_at,triggered_price,created_at)"
            " VALUES(?,?,?,?,?,?,1,NULL,NULL,?)",
            (symbol, code, name or "", direction, float(price),
             (note or "")[:200], int(time.time())))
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
    with _lock:
        rows = _db().execute(sql, args).fetchall()
    return [_alert_row(r) for r in rows]


def delete_price_alert(alert_id):
    with _lock:
        cur = _db().execute("DELETE FROM price_alerts WHERE id=?",
                            (alert_id,))
        _db().commit()
        return cur.rowcount > 0


def mark_alert_triggered(alert_id, ts, price):
    """Record first trigger only; returns True if this call triggered."""
    with _lock:
        cur = _db().execute(
            "UPDATE price_alerts SET triggered_at=?, triggered_price=?"
            " WHERE id=? AND triggered_at IS NULL AND active=1",
            (int(ts), float(price), alert_id))
        _db().commit()
        return cur.rowcount > 0


def triggered_alerts_since(since_ts):
    with _lock:
        rows = _db().execute(
            f"SELECT {_ALERT_COLS} FROM price_alerts"
            " WHERE triggered_at IS NOT NULL AND triggered_at>=?"
            " ORDER BY triggered_at DESC", (int(since_ts),)).fetchall()
    return [_alert_row(r) for r in rows]


def recent_events_since(table, since_ts, limit=500):
    """Persisted anomaly/news payloads at/after since_ts, newest first.

    table is an internal constant (anomaly_events|news_events), never
    user input. Each item gains its row ts (news payloads lack one)."""
    assert table in ("anomaly_events", "news_events")
    with _lock:
        rows = _db().execute(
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
             "price_alerts", "picks_snapshots")
    out = {}
    with _lock:
        for name in names:
            try:
                out[name] = _db().execute(
                    f"SELECT COUNT(*) FROM {name}").fetchone()[0]
            except Exception:
                out[name] = -1
    return out


# ---- online backup / restore (SQLite backup API) ----

REQUIRED_TABLES = {"minute_aggregates", "anomaly_events", "news_events",
                   "source_health", "notes", "symbol_cache"}


def export_backup_bytes():
    """Consistent online backup of the live DB as bytes."""
    fd, tmp = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        with _lock:
            dest = sqlite3.connect(tmp)
            try:
                _db().backup(dest)
            finally:
                dest.close()
        with open(tmp, "rb") as f:
            return f.read()
    finally:
        os.unlink(tmp)


def validate_backup_bytes(data):
    """Return table set if data is a healthy guanlan DB, else raise."""
    if not data.startswith(b"SQLite format 3\x00"):
        raise ValueError("not a SQLite database file")
    fd, tmp = tempfile.mkstemp(suffix=".db")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        conn = sqlite3.connect(f"file:{tmp}?mode=ro", uri=True)
        try:
            ok = conn.execute("PRAGMA integrity_check").fetchone()[0]
            if ok != "ok":
                raise ValueError(f"integrity_check failed: {ok}")
            tables = {r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            conn.close()
    finally:
        os.unlink(tmp)
    missing = REQUIRED_TABLES - tables
    if missing:
        raise ValueError(f"missing tables: {sorted(missing)}")
    return tables


def restore_backup_bytes(data):
    """Validate, snapshot current DB, then restore via backup API."""
    validate_backup_bytes(data)
    fd, tmp = tempfile.mkstemp(suffix=".db")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        with _lock:
            src = sqlite3.connect(tmp)
            try:
                src.backup(_db())
            finally:
                src.close()
            _db().execute("PRAGMA journal_mode=WAL")
            _db().commit()
    finally:
        os.unlink(tmp)
    # Bring restored (possibly older) schema up to head.
    if _db_path:
        run_migrations(_db_path)
