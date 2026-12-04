"""Cadence commune aux threads et pause globale lors d'une surcharge IGN."""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable
from urllib.parse import urlsplit


class SharedRateLimiter:
    """Espace les départs, sans rafale, y compris les nouvelles tentatives.

    Une pause serveur repousse tous les départs encore en attente. L'attente
    se fait hors verrou pour qu'une réponse 429/503 puisse prolonger la pause.
    """

    def __init__(
        self, rate: float, *, clock: Callable = time.monotonic, sleep: Callable = time.sleep
    ) -> None:
        if not math.isfinite(rate) or rate <= 0:
            raise ValueError("La cadence doit etre finie et strictement positive")
        self.interval = 1 / rate
        self.clock, self.sleep = clock, sleep
        self.lock = threading.Lock()
        self.next_start = 0.0

    def wait(self) -> None:
        while True:
            with self.lock:
                now = self.clock()
                delay = self.next_start - now
                if delay <= 0:
                    self.next_start = now + self.interval
                    return
            self.sleep(delay)

    def defer(self, seconds: float) -> None:
        with self.lock:
            self.next_start = max(self.next_start, self.clock() + seconds)

    def restrict(self, rate: float) -> None:
        with self.lock:
            self.interval = max(self.interval, 1 / rate)


_LIMITERS: dict[str, SharedRateLimiter] = {}
_LOCK = threading.Lock()


def ign_limiter(url: str, rate: float) -> SharedRateLimiter:
    """Un limiteur par hôte dans le processus, même avec plusieurs clients.

    Si leurs configurations diffèrent, la cadence la plus basse s'applique.
    Cela ne coordonne pas des machines ou processus indépendants.
    """
    host = urlsplit(url).netloc
    with _LOCK:
        if host not in _LIMITERS:
            _LIMITERS[host] = SharedRateLimiter(rate)
        limiter = _LIMITERS[host]
        limiter.restrict(rate)
        return limiter
