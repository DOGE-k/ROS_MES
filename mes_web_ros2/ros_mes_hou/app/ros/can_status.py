"""Wake CAN status WebSockets when the rosbridge or CAN state changes."""

import asyncio
from contextlib import contextmanager
from threading import Lock


class CanStatusUpdates:
    def __init__(self):
        self._listeners: set[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = set()
        self._lock = Lock()

    @contextmanager
    def subscribe(self):
        event = asyncio.Event()
        listener = asyncio.get_running_loop(), event
        with self._lock:
            self._listeners.add(listener)
        try:
            yield event
        finally:
            with self._lock:
                self._listeners.discard(listener)

    def notify(self):
        with self._lock:
            listeners = tuple(self._listeners)
        try:
            current = asyncio.get_running_loop()
        except RuntimeError:
            current = None
        for loop, event in listeners:
            try:
                if loop is current:
                    event.set()
                else:
                    loop.call_soon_threadsafe(event.set)
            except RuntimeError:
                pass


can_status_updates = CanStatusUpdates()
