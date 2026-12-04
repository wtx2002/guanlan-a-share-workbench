import os

DB_PATH = os.environ.get("GUANLAN_DB", os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "guanlan.db"))
MARKET_INTERVAL = int(os.environ.get("GUANLAN_MARKET_INTERVAL", "15"))
NEWS_INTERVAL = int(os.environ.get("GUANLAN_NEWS_INTERVAL", "30"))
# Set GUANLAN_FORCE_COLLECT=1 to collect outside trading hours (debugging).
FORCE_COLLECT = os.environ.get("GUANLAN_FORCE_COLLECT", "0") == "1"

# Optional LLM research report. Default OFF: without an explicit opt-in
# plus key and model, reports stay on the local rule engine and nothing
# is sent out. Never commit a real key; set it only in the environment.
LLM_ENABLED = os.environ.get("GUANLAN_LLM_ENABLED", "0") == "1"
LLM_API_KEY = os.environ.get("GUANLAN_LLM_API_KEY", "")
LLM_BASE_URL = os.environ.get(
    "GUANLAN_LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/")
LLM_MODEL = os.environ.get("GUANLAN_LLM_MODEL", "")
LLM_TIMEOUT = float(os.environ.get("GUANLAN_LLM_TIMEOUT", "30"))

def _int_env(name, default):
    try:
        return int(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return default


def _float_env(name, default):
    try:
        return float(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return default


# Optional Tushare risk-factor provider (质押/解禁/研发资本化).
# Zero-key compatible: token defaults empty, provider silently
# skips and checks stay 无数据 under the downgrade lock. Never
# commit a real token; set it only in the environment / .env.
TUSHARE_TOKEN = os.environ.get("GUANLAN_TUSHARE_TOKEN", "")
TUSHARE_QPS = _float_env("GUANLAN_TUSHARE_QPS", 2.0)
TUSHARE_TIMEOUT = _float_env("GUANLAN_TUSHARE_TIMEOUT", 15.0)


# Storage governance (diagnosis Phase 3). Retention days for the
# high-volume event tables; <=0 disables pruning for that table
# (keep forever). Pruning runs at collector start and once per
# calendar day in the market loop (database.prune_expired).
ANOMALY_RETENTION_DAYS = _int_env("GUANLAN_ANOMALY_RETENTION_DAYS", 90)
NEWS_RETENTION_DAYS = _int_env("GUANLAN_NEWS_RETENTION_DAYS", 90)
COLLECTOR_ROUNDS_RETENTION_DAYS = _int_env(
    "GUANLAN_COLLECTOR_ROUNDS_RETENTION_DAYS", 90)

# Restore upload cap (bytes). The API streams the body and aborts
# past the cap instead of buffering an unbounded upload in memory.
# Default 1 GiB: 7 days of per-minute market snapshots make legit
# backups large; raise via env if a real backup exceeds it.
RESTORE_MAX_BYTES = _int_env("GUANLAN_RESTORE_MAX_BYTES",
                             1024 * 1024 * 1024)

# Collector file lock (single-collector guard for multi-worker runs).
# Defaults to a file next to the SQLite DB so all workers sharing one DB
# contend for the same lock.
COLLECTOR_LOCK_PATH = os.environ.get(
    "GUANLAN_COLLECTOR_LOCK", DB_PATH + ".collector.lock")


# Optional Feishu/WeCom webhook push (price alerts + 09:10/15:10
# briefings). Default empty URL = disabled, zero outbound requests.
# Never commit a real webhook URL; set it only in the environment.
WEBHOOK_URL = os.environ.get("GUANLAN_WEBHOOK_URL", "").strip()
WEBHOOK_TYPE = os.environ.get(
    "GUANLAN_WEBHOOK_TYPE", "feishu").strip().lower()
WEBHOOK_TIMEOUT = _float_env("GUANLAN_WEBHOOK_TIMEOUT", 5.0)
