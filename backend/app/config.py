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

# Collector file lock (single-collector guard for multi-worker runs).
# Defaults to a file next to the SQLite DB so all workers sharing one DB
# contend for the same lock.
COLLECTOR_LOCK_PATH = os.environ.get(
    "GUANLAN_COLLECTOR_LOCK", DB_PATH + ".collector.lock")
