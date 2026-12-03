"""Unified outbound HTTP exit with a pooled httpx.Client.

Diagnosis Phase 3: every source used urllib.request.urlopen, so each
request paid a fresh TCP+TLS handshake with no keep-alive (the Sina
paginated supplement alone was ~59 handshakes per board refresh).
All outbound calls now go through one process-wide httpx.Client
(connection pool + keep-alive; httpx.Client is thread-safe, and the
collectors call it from thread pools).

Semantics preserved from the urllib era:
- per-call timeout is passed through unchanged (httpx applies it to
  connect/read/write/pool phases rather than as one socket timeout);
- HTTP error statuses raise (raise_for_status, like urllib's
  HTTPError) instead of returning an error body as data;
- redirects are followed; TLS verification stays on;
- response bytes are decoded by the caller-chosen encoding with
  errors="replace", exactly as before;
- if httpx is not installed (older venv), fall back to urllib so a
  missing optional install degrades to the old behaviour instead of
  breaking collection. A failed httpx request itself is NOT retried
  via urllib: that would double the timeout and mask the failure;
  callers keep their existing per-source fallback handling.
"""
import logging
import threading
import urllib.request

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_client = None
_client_override = None  # tests may inject a MockTransport client

# 16 concurrent Sina batches + news/capital/financial legs overlap;
# 64 connections leaves headroom without unbounded socket growth.
MAX_CONNECTIONS = 64
MAX_KEEPALIVE = 32
KEEPALIVE_EXPIRY = 30.0


def _get_client():
    global _client
    if _client_override is not None:
        return _client_override
    if _client is None:
        with _lock:
            if _client is None:
                import httpx
                _client = httpx.Client(
                    limits=httpx.Limits(
                        max_connections=MAX_CONNECTIONS,
                        max_keepalive_connections=MAX_KEEPALIVE,
                        keepalive_expiry=KEEPALIVE_EXPIRY),
                    follow_redirects=True)
    return _client


def set_client_for_tests(client):
    """Inject a client (e.g. httpx.MockTransport) or None to clear."""
    global _client_override
    _client_override = client


def close_client():
    global _client
    with _lock:
        client, _client = _client, None
    if client is not None:
        client.close()


def _urllib_bytes(method, url, timeout, headers, data):
    req = urllib.request.Request(url, data=data, headers=headers or {},
                                 method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def request_bytes(method, url, timeout=12, headers=None, data=None):
    """One HTTP request -> response body bytes. Raises on transport
    failure and on HTTP error status (urllib-compatible)."""
    try:
        import httpx  # noqa: F401
    except ImportError:
        logger.warning("httpx not installed; urllib fallback for %s",
                       url)
        return _urllib_bytes(method, url, timeout, headers, data)
    resp = _get_client().request(method, url, headers=headers,
                                 content=data, timeout=timeout)
    resp.raise_for_status()
    return resp.content


def request_text(method, url, timeout=12, headers=None, data=None,
                 encoding="utf-8"):
    return request_bytes(method, url, timeout=timeout, headers=headers,
                         data=data).decode(encoding, "replace")


def get_text(url, timeout=12, headers=None, encoding="utf-8"):
    return request_text("GET", url, timeout=timeout, headers=headers,
                        encoding=encoding)
