from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import httpx
import pytest

from travel_times.config import IgnSettings
from travel_times.ign_client import IgnRouteClient, retry_after_seconds
from travel_times.models import CityRecord
from travel_times.rate_limit import SharedRateLimiter, ign_limiter

A = CityRecord("A", "A", "PC", 45, 4)
B = CityRecord("B", "B", "PC", 46, 5)


class Clock:
    def __init__(self):
        self.value = 0.0
        self.lock = threading.Lock()

    def time(self):
        with self.lock:
            return self.value

    def sleep(self, seconds):
        with self.lock:
            self.value += seconds


def test_global_spacing_and_pause():
    clock = Clock()
    limiter = SharedRateLimiter(5, clock=clock.time, sleep=clock.sleep)
    starts = []
    for _ in range(10):
        limiter.wait()
        starts.append(clock.time())
    assert all(b - a >= 0.2 - 1e-9 for a, b in zip(starts, starts[1:], strict=False))
    limiter.defer(5)
    limiter.wait()
    assert clock.time() >= starts[-1] + 5
    assert ign_limiter("https://example.test/a", 5) is ign_limiter("https://example.test/b", 4)


@pytest.mark.parametrize("status", [429, 503])
def test_overload_retries_through_global_limiter(status):
    clock = Clock()
    limiter = SharedRateLimiter(5, clock=clock.time, sleep=clock.sleep)
    starts = []

    def handler(request):
        starts.append(clock.time())
        if len(starts) == 1:
            return httpx.Response(status, headers={"Retry-After": "3"})
        return httpx.Response(200, json={"duration": 120, "distance": 2000})

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        client = IgnRouteClient(IgnSettings(), client=http, rate_limiter=limiter)
        assert client.route(A, B).route_status == "ok"
    assert starts == [0, 3]


def test_retry_exhaustion_also_delays_other_routes():
    clock = Clock()
    limiter = SharedRateLimiter(5, clock=clock.time, sleep=clock.sleep)
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(503))) as http:
        client = IgnRouteClient(IgnSettings(max_retries=2), client=http, rate_limiter=limiter)
        assert client.route(A, B).route_status == "http_error"
    assert clock.time() == 1
    limiter.wait()
    assert clock.time() == 3


def test_retry_after_http_date_and_invalid_header():
    date = format_datetime(datetime.now(UTC) + timedelta(seconds=30), usegmt=True)
    assert 28 <= retry_after_seconds(httpx.Response(429, headers={"Retry-After": date})) <= 30
    for value in ("invalid", "-3", "inf", "NaN"):
        assert retry_after_seconds(httpx.Response(429, headers={"Retry-After": value})) == 0


def test_parallel_requests_are_really_in_flight():
    barrier = threading.Barrier(2)
    calls = []

    def handler(request):
        calls.append(request)
        barrier.wait(timeout=3)
        return httpx.Response(200, json={"duration": 60, "distance": 1000})

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        client = IgnRouteClient(IgnSettings(), client=http, rate_limiter=SharedRateLimiter(100))
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda pair: client.route(*pair), [(A, B), (B, A)]))
    assert len(calls) == 2
    assert all(r.route_status == "ok" for r in results)


@pytest.mark.parametrize(
    "values",
    [
        {"max_workers": 0},
        {"rate_limit_per_sec": 0},
        {"rate_limit_per_sec": float("inf")},
        {"max_retries": 0},
    ],
)
def test_invalid_parallel_configuration(values):
    with pytest.raises(ValueError):
        IgnSettings(**values)
