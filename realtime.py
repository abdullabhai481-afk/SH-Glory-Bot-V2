# -*- coding: utf-8 -*-
"""SH WEBLAB — real-time event bus (SSE / WebSocket push).

Any state change (order created, bot online, glory gained, match finished …)
is published here and pushed to connected clients instantly.
"""

import asyncio
import json
import threading
import time
from typing import Dict, Optional, Set


def _put_nowait(q, ev) -> None:
    try:
        q.put_nowait(ev)
    except asyncio.QueueFull:
        try:
            q.get_nowait()
        except Exception:
            pass
        try:
            q.put_nowait(ev)
        except Exception:
            pass


class EventBus:
    def __init__(self):
        self._lock = threading.Lock()
        self._subs: Dict[int, dict] = {}
        self._seq = 0
        self.events = 0

    def subscribe(self, owners=None, loop=None):
        loop = loop or asyncio.get_running_loop()
        q: asyncio.Queue = asyncio.Queue(maxsize=500)
        with self._lock:
            self._seq += 1
            sid = self._seq
            self._subs[sid] = {
                "queue": q,
                "loop": loop,
                "owners": (set(str(o) for o in owners if o) if owners else None),
            }
        return sid, q

    def unsubscribe(self, sid) -> None:
        with self._lock:
            self._subs.pop(sid, None)

    def publish(self, event: dict, owners=None) -> None:
        if not isinstance(event, dict):
            return
        ev = dict(event)
        ev.setdefault("ts", time.time())
        self.events += 1
        want = None
        if owners is not None:
            want = set(str(o) for o in owners if o)
        with self._lock:
            subs = list(self._subs.values())
        for sub in subs:
            oset = sub["owners"]
            if oset is not None:
                if want is None:
                    pass  # broadcast -> everyone sees it
                elif not (oset & want):
                    continue
            try:
                sub["loop"].call_soon_threadsafe(_put_nowait, sub["queue"], ev)
            except Exception:
                pass

    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subs)

    def stats(self) -> dict:
        return {"subscribers": self.subscriber_count(), "events": self.events}


BUS = EventBus()


def publish(topic: str, owners=None, **data) -> None:
    ev = {"type": topic}
    ev.update(data)
    BUS.publish(ev, owners=owners)
