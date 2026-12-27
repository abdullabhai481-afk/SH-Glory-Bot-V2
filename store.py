# -*- coding: utf-8 -*-
"""SH WEBLAB — debounced, atomic JSON storage (for 1000s of guilds).

Writing a whole JSON file on every tiny change (every bot login, every match,
every guild refresh) is what kills the process when thousands of orders run
at the same time.  Every store here:

  * is loaded ONCE into memory (no re-reading a 20 MB file every few seconds)
  * is marked dirty on change and flushed at most every ~2 seconds by ONE
    background thread (atomic tmp + os.replace, so a crash never corrupts it)

Use `flush_all()` on shutdown.
"""

import json
import os
import threading
import time


class DebouncedStore:
    def __init__(self, path, default_factory=dict, serializer=None, deserializer=None,
                 min_interval=1.5, indent=None):
        self.path = str(path)
        self._default_factory = default_factory
        self._serializer = serializer
        self._deserializer = deserializer
        self._min_interval = float(min_interval)
        self._indent = indent
        self._lock = threading.RLock()
        self._data = None
        self._loaded = False
        self._dirty = False
        self._last_flush = 0.0
        self.flushes = 0

    # ---------- load ----------
    def _read_disk(self):
        try:
            if os.path.exists(self.path):
                with open(self.path, "r", encoding="utf-8") as f:
                    content = f.read().strip()
                if content:
                    d = json.loads(content)
                    if self._deserializer is not None:
                        d = self._deserializer(d)
                    sample = self._default_factory()
                    if isinstance(d, type(sample)):
                        return d
        except Exception:
            pass
        return self._default_factory()

    def load(self):
        with self._lock:
            if not self._loaded:
                self._data = self._read_disk()
                self._loaded = True
            return self._data

    def data(self):
        return self.load()

    def replace(self, new_data):
        """Swap the in-memory object (same type as the default factory)."""
        with self._lock:
            self._data = new_data
            self._loaded = True
            self._dirty = True

    def mark_dirty(self):
        with self._lock:
            self._dirty = True

    # ---------- flush ----------
    def flush(self, force=False):
        with self._lock:
            if not self._dirty and not force:
                return False
            now = time.time()
            if not force and (now - self._last_flush) < self._min_interval:
                return False
            data = self._data if self._data is not None else self._default_factory()
            self._dirty = False
            self._last_flush = now
        try:
            tmp = "%s.tmp.%d" % (self.path, os.getpid())
            kwargs = {"ensure_ascii": False}
            if self._serializer is not None:
                kwargs["default"] = self._serializer
            if self._indent is not None:
                kwargs["indent"] = self._indent
            else:
                kwargs["separators"] = (",", ":")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, **kwargs)
            os.replace(tmp, self.path)
            with self._lock:
                self.flushes += 1
            return True
        except Exception:
            with self._lock:
                self._dirty = True
            return False


_STORES = []
_BG_LOCK = threading.Lock()
_BG_STARTED = False


def _bg_loop():
    while True:
        time.sleep(2.0)
        for s in list(_STORES):
            try:
                s.flush(force=False)
            except Exception:
                pass


def register(store_obj):
    global _BG_STARTED
    with _BG_LOCK:
        _STORES.append(store_obj)
        if not _BG_STARTED:
            _BG_STARTED = True
            t = threading.Thread(target=_bg_loop, name="sh-store-flush", daemon=True)
            t.start()
    return store_obj


def flush_all():
    for s in list(_STORES):
        try:
            s.flush(force=True)
        except Exception:
            pass
