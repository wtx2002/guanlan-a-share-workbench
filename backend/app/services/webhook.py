"""Optional Feishu / WeCom webhook push (alerts + briefings).

Default OFF: with no GUANLAN_WEBHOOK_URL configured every entry
point returns immediately and makes zero outbound requests (the
zero-key degradation contract, same as Tushare/LLM). When
configured, sends go through the pooled http_client exit with a
short timeout and a dedicated circuit breaker: repeated failures
open the breaker (60->180->600s cooldown via resilience) and
further pushes are dropped, never retried in a hot loop and never
allowed to block or crash collection -- callers fire-and-forget
from a daemon thread.

Payload shapes (text messages only; no signing secret support --
keep the webhook URL itself secret, it is a bearer credential):
- feishu: {"msg_type": "text", "content": {"text": ...}}
- wecom:  {"msgtype": "text", "text": {"content": ...}}
"""
import json
import logging
import threading

from .. import config, http_client, resilience

logger = logging.getLogger(__name__)

TYPES = ("feishu", "wecom")
MAX_TEXT = 4000  # both platforms cap text bodies; truncate, say so


def configured(url=None):
    return bool((config.WEBHOOK_URL if url is None else url).strip())


def build_payload(text, kind=None):
    """Platform payload dict for a plain-text message."""
    kind = (kind or config.WEBHOOK_TYPE or "feishu").strip().lower()
    if kind not in TYPES:
        raise ValueError(f"unknown webhook type: {kind!r} "
                         "(expected feishu|wecom)")
    body = str(text or "")
    if len(body) > MAX_TEXT:
        body = body[:MAX_TEXT] + "\n…（已截断）"
    if kind == "wecom":
        return {"msgtype": "text", "text": {"content": body}}
    return {"msg_type": "text", "content": {"text": body}}


def send_text(text, url=None, kind=None, timeout=None):
    """Send one text message. Returns a status dict, never raises.

    status: disabled (no URL, zero requests) | sent | dropped
    (breaker open) | failed (transport/HTTP error, breaker fed).
    """
    target = (config.WEBHOOK_URL if url is None else url).strip()
    if not target:
        return {"status": "disabled", "sent": False}
    breaker = resilience.get_breaker("webhook")
    if not breaker.allow():
        logger.warning("webhook circuit open; push dropped")
        return {"status": "dropped", "sent": False,
                "breaker": breaker.snapshot()}
    try:
        payload = build_payload(text, kind)
        http_client.request_bytes(
            "POST", target,
            timeout=config.WEBHOOK_TIMEOUT if timeout is None
            else timeout,
            headers={"Content-Type": "application/json"},
            data=json.dumps(payload, ensure_ascii=False).encode())
    except Exception as exc:  # degrade, never propagate to collector
        breaker.record_failure(exc)
        logger.warning("webhook send failed: %s", exc)
        return {"status": "failed", "sent": False,
                "error": f"{type(exc).__name__}: {exc}"[:200]}
    breaker.record_success()
    return {"status": "sent", "sent": True}


def send_text_async(text):
    """Fire-and-forget send on a daemon thread (collector path)."""
    if not configured():
        return {"status": "disabled", "sent": False}
    threading.Thread(target=send_text, args=(text,),
                     daemon=True).start()
    return {"status": "queued", "sent": False}


def alert_text(alert):
    """One triggered price alert -> push text (remind only)."""
    return (f"【观澜价格预警】{alert.get('name') or ''}"
            f"({alert.get('code') or ''}) "
            f"{alert.get('direction_label') or ''}"
            f"{alert.get('price')}，触发价 "
            f"{alert.get('triggered_price')}，行情时间 "
            f"{alert.get('triggered_quote_time') or '未知'}。"
            "只提醒，不自动下单。")


def notify_alerts(alerts):
    """Push each newly triggered alert; no-op when unconfigured."""
    if not alerts or not configured():
        return {"status": "disabled", "sent": False}
    return send_text_async("\n".join(alert_text(a) for a in alerts))
