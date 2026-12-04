"""In-process pub/sub for SSE. Collector threads publish; the SSE
endpoint subscribes. Bounded queues: slow clients drop oldest events
instead of blocking collectors."""
import logging
import queue
import threading

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_subscribers = set()


def subscribe():
    q = queue.Queue(maxsize=200)
    with _lock:
        _subscribers.add(q)
    return q


def unsubscribe(q):
    with _lock:
        _subscribers.discard(q)


def publish(event_type, payload):
    msg = (event_type, payload)
    with _lock:
        subs = list(_subscribers)
    for q in subs:
        try:
            q.put_nowait(msg)
        except queue.Full:
            try:
                q.get_nowait()
                q.put_nowait(msg)
            except Exception:
                logger.warning("sse queue drop failed", exc_info=True)


def subscriber_count():
    with _lock:
        return len(_subscribers)
