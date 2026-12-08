"""Bounded, opt-in local recording of manual quest observations."""
import json
import os
import time
from threading import Lock

MAX_EVENTS = 2000
MAX_BYTES = 2 * 1024 * 1024

class RouteRecorder:
    def __init__(self, path):
        self.path = path
        self.lock = Lock()
        self.active = False
        self.events = []
        self.started = None
        self.reason = None
        self.bytes = 0
        self.dirty = False
        self.last_flush = 0.0

    def start(self):
        with self.lock:
            if self.active:
                return False
            self.active = True
            self.events = []
            self.started = time.time()
            self.reason = None
            self.bytes = 0
            self.dirty = True
            self.last_flush = 0.0
            return True

    def add(self, kind, data):
        with self.lock:
            if not self.active:
                return
            event = {"seconds": round(time.time() - self.started, 3),
                     "kind": kind, "data": data}
            try:
                encoded = json.dumps(event, ensure_ascii=False, allow_nan=False,
                                     separators=(",", ":")).encode("utf-8")
            except (ValueError, TypeError):
                return
            if len(self.events) >= MAX_EVENTS or self.bytes + len(encoded) + 1 > MAX_BYTES:
                self.active = False
                self.reason = "Достигнут лимит записи"
                self.dirty = True
                return
            # Detach from mutable live state.
            self.events.append(json.loads(encoded))
            self.bytes += len(encoded) + 1
            self.dirty = True

    def stop(self, reason="Остановлено вручную"):
        with self.lock:
            if self.active:
                self.active = False
                self.reason = reason
                self.dirty = True

    def summary(self):
        with self.lock:
            return {"active": self.active, "events": len(self.events),
                    "reason": self.reason}

    def flush(self, force=False):
        with self.lock:
            now = time.monotonic()
            if not self.dirty or (not force and now - self.last_flush < 3):
                return
            payload = {"format": 1, "started_at_unix": self.started,
                       "active": self.active, "reason": self.reason,
                       "events": self.events}
            tmp = self.path.with_suffix(".tmp")
            try:
                with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
                    json.dump(payload, f, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
                tmp.replace(self.path)
            except OSError:
                self.active = False
                self.reason = "Ошибка сохранения маршрута"
                return
            self.last_flush = now
            self.dirty = False
