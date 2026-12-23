from __future__ import annotations

import csv
import hashlib
import sqlite3
import threading
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from travel_times import db
from travel_times.cli import app
from travel_times.config import Settings, load_settings
from travel_times.ign_client import IgnRouteClient
from travel_times.models import CityRecord, RouteResult
from travel_times.pipeline import compute_shared_routes
from travel_times.rate_limit import SharedRateLimiter
from travel_times.shared_cache import CachedRoute, SharedRouteCache

NOW = datetime(2026, 12, 3, tzinfo=UTC)
CITIES = [CityRecord("01001", "A", "PC", 45, 4), CityRecord("2A001", "B", "TPC", 46, 5)]


def result(origin="01001", destination="2A001", **kwargs):
    return RouteResult(
        origin,
        destination,
        "ok",
        duration_sec=90,
        distance_m=1250,
        resource="bdtopo-osrm",
        **kwargs,
    )


@pytest.fixture
def settings(tmp_path):
    seed = tmp_path / "seed.sqlite"
    with closing(db.connect(seed)) as conn:
        db.init_db(conn)
        db.upsert_city_records(conn, CITIES)
        db.upsert_travel_time(conn, result())
        conn.execute("UPDATE travel_times SET computed_at = ?", (NOW.isoformat(),))
        conn.commit()
    return Settings.model_validate(
        {
            "shared_cache": {"path": tmp_path / "cache.csv", "seed_sqlite_path": seed},
            "runtime": {"mode": "ign", "allow_network": True},
            "ign": {"max_workers": 1},
        }
    )


def cache_for(settings):
    return SharedRouteCache(
        settings.shared_cache.path,
        settings.shared_cache.seed_sqlite_path,
        max_age_years=settings.shared_cache.max_age_years,
    )


def test_seed_preserves_dates_units_direction_and_source(settings):
    before = settings.shared_cache.seed_sqlite_path.read_bytes()
    with cache_for(settings) as cache:
        row = cache.get("01001", "2A001", now=NOW)
        assert row.minutes == 1.5
        assert row.km == 1.25
        assert row.calculated_at == NOW.isoformat()
        assert cache.get("2A001", "01001", now=NOW) is None
    # La seconde ouverture n'a même plus besoin du fichier de départ.
    settings.shared_cache.seed_sqlite_path.rename(
        settings.shared_cache.seed_sqlite_path.with_suffix(".old")
    )
    with cache_for(settings) as cache:
        assert len(cache.rows) == 1
    assert settings.shared_cache.seed_sqlite_path.with_suffix(".old").read_bytes() == before


def test_age_boundary_and_leap_year():
    row = CachedRoute("A", "B", 1, 2, "2020-02-29T00:00:00+00:00")
    assert row.fresh(datetime(2025, 2, 28, tzinfo=UTC), 5)
    assert not row.fresh(datetime(2025, 3, 1, tzinfo=UTC), 5)
    boundary = CachedRoute("A", "B", 1, 2, "2021-12-03T00:00:00+00:00")
    assert boundary.fresh(NOW, 5)
    assert not boundary.fresh(NOW + timedelta(microseconds=1), 5)
    assert boundary.fresh(NOW, 6)
    assert not boundary.fresh(datetime(2020, 1, 1, tzinfo=UTC), 5)


def test_fsync_append_partial_tail_and_exclusive_writer(settings, monkeypatch):
    syncs = []
    import travel_times.shared_cache as module

    real_sync = module.os.fsync
    monkeypatch.setattr(module.os, "fsync", lambda fd: (syncs.append(fd), real_sync(fd))[-1])
    with cache_for(settings) as cache:
        with pytest.raises(sqlite3.OperationalError), cache_for(settings):
            pass
        assert cache.save(result("2A001", "01001"), now=NOW)
    assert len(syncs) >= 2  # initialisation puis ajout individuel
    with settings.shared_cache.path.open("ab") as file:
        file.write(b"unfinished,record")
    with cache_for(settings) as cache:
        assert len(cache.rows) == 2
    assert settings.shared_cache.path.read_bytes().endswith(b"\n")


def test_corrupt_complete_row_is_not_silently_discarded(settings):
    with cache_for(settings):
        pass
    with settings.shared_cache.path.open("a") as file:
        file.write("bad,row\n")
    with pytest.raises(ValueError), cache_for(settings):
        pass


def test_failures_do_not_replace_expired_success(settings):
    with cache_for(settings) as cache:
        assert not cache.save(RouteResult("01001", "2A001", "http_error"), now=NOW)
        assert cache.get("01001", "2A001", now=NOW) is not None
        assert not cache.save(RouteResult("01001", "2A001", "ok", distance_m=1), now=NOW)
        with pytest.raises(ValueError):
            cache.save(result(engine="offline"), now=NOW)


class CountingClient:
    def __init__(self):
        self.calls = []

    def route(self, origin, destination):
        self.calls.append((origin.insee_code, destination.insee_code))
        return result(origin.insee_code, destination.insee_code)


def test_pipeline_only_missing_then_no_network(settings):
    client = CountingClient()
    report = compute_shared_routes(CITIES, settings, client=client, now=NOW)
    assert report == {
        "candidates": 2,
        "cached": 1,
        "missing_or_expired": 1,
        "computed": 1,
        "failed": 0,
    }
    assert client.calls == [("2A001", "01001")]
    settings.runtime.allow_network = False
    report = compute_shared_routes(CITIES, settings, client=client)
    assert report["computed"] == 0
    assert len(client.calls) == 1


def test_expired_pair_is_refreshed_and_latest_line_wins(settings):
    client = CountingClient()
    report = compute_shared_routes(CITIES, settings, client=client, now=NOW.replace(year=2032))
    assert report["computed"] == 2
    with cache_for(settings) as cache:
        assert len(cache.rows) == 2
        assert cache.rows[("01001", "2A001")].calculated_at != NOW.isoformat()
    with settings.shared_cache.path.open() as file:
        assert len(list(csv.DictReader(file))) == 3


def test_no_network_without_authorization_and_dry_run(settings):
    settings.runtime.allow_network = False
    client = CountingClient()
    report = compute_shared_routes(CITIES, settings, client=client, dry_run=True, now=NOW)
    assert report["missing_or_expired"] == 1
    with pytest.raises(ValueError, match="reseau non autorise"):
        compute_shared_routes(CITIES, settings, client=client, now=NOW)
    assert client.calls == []


def test_interrupted_run_keeps_completed_routes(settings):
    with closing(db.connect(settings.shared_cache.seed_sqlite_path)) as conn:
        conn.execute("DELETE FROM travel_times")
        conn.commit()

    class InterruptedClient(CountingClient):
        def route(self, origin, destination):
            if self.calls:
                raise KeyboardInterrupt("interruption simulee")
            return super().route(origin, destination)

    with pytest.raises(KeyboardInterrupt):
        compute_shared_routes(CITIES, settings, client=InterruptedClient(), now=NOW)
    resumed = CountingClient()
    report = compute_shared_routes(CITIES, settings, client=resumed)
    assert report["cached"] == 1
    assert resumed.calls == [("2A001", "01001")]


def test_limit_applies_to_missing_pairs(settings):
    settings.runtime.max_couples = 1
    client = CountingClient()
    assert compute_shared_routes(CITIES, settings, client=client, now=NOW)["computed"] == 1


def test_cli_dry_run_without_network(settings, tmp_path):
    import yaml

    config = tmp_path / "settings.yaml"
    config.write_text(yaml.safe_dump(settings.model_dump(mode="json")), encoding="utf-8")
    invocation = CliRunner().invoke(app, ["--config", str(config), "compute-shared", "--dry-run"])
    assert invocation.exit_code == 0, invocation.output
    assert "missing_or_expired: 1" in invocation.output


def test_pipeline_parallel_mock_ign_saves_all_results(settings):
    with closing(db.connect(settings.shared_cache.seed_sqlite_path)) as conn:
        conn.execute("DELETE FROM travel_times")
        conn.commit()
    settings.ign.max_workers = 2
    barrier = threading.Barrier(2)

    def handler(request):
        barrier.wait(timeout=3)
        return httpx.Response(200, json={"duration": 60, "distance": 1000})

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        client = IgnRouteClient(settings.ign, client=http, rate_limiter=SharedRateLimiter(100))
        report = compute_shared_routes(CITIES, settings, client=client, now=NOW)
    assert report["computed"] == 2
    with cache_for(settings) as cache:
        assert len(cache.rows) == 2


def test_env_key_and_cache_paths(tmp_path, monkeypatch):
    config = tmp_path / "settings.yaml"
    config.write_text("shared_cache:\n  path: cache.csv\n  seed_sqlite_path: seed.sqlite\n")
    monkeypatch.setenv("IGN_API_KEY", "test-placeholder")
    settings = load_settings(config)
    assert settings.ign.api_key == "test-placeholder"
    assert settings.shared_cache.path == tmp_path / "cache.csv"
    assert settings.shared_cache.seed_sqlite_path == tmp_path / "seed.sqlite"


def test_failure_is_counted_and_retried(settings):
    class FailedClient:
        def route(self, origin, destination):
            return RouteResult(origin.insee_code, destination.insee_code, "http_error")

    for _ in range(2):
        report = compute_shared_routes(CITIES, settings, client=FailedClient(), now=NOW)
        assert report["failed"] == 1
        assert report["computed"] == 0


def test_only_ign_no_path_404_is_set_aside(settings):
    """Le 404 « No path found » est écarté si l'appelant le demande ; tout autre 404 reste un échec."""

    reponse = {"json": {"error": {"message": "No path found"}}}
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(404, **reponse))) as http:
        client = IgnRouteClient(settings.ign, client=http, rate_limiter=SharedRateLimiter(100))
        assert compute_shared_routes(CITIES, settings, client=client, now=NOW)["failed"] == 1
        ecartes = []
        report = compute_shared_routes(CITIES, settings, client=client, now=NOW, no_path=ecartes)
        assert ecartes == [("2A001", "01001")]
        assert (report["computed"], report["failed"]) == (0, 0)
        reponse = {"json": {"error": {"message": "Not found"}}}
        ecartes.clear()
        assert compute_shared_routes(CITIES, settings, client=client, now=NOW, no_path=ecartes)["failed"] == 1
        assert ecartes == []


SEED_STAGE = Path(__file__).resolve().parents[3] / "donnees/cache/travel_times.sqlite"


@pytest.mark.skipif(
    not SEED_STAGE.exists(),
    reason="données du stage absentes (copie publique du dépôt, D-034)",
)
def test_ear2027_all_61140_candidates_are_cached(tmp_path, monkeypatch):
    """Données réelles, cache temporaire et échec immédiat au moindre HTTP."""
    root = Path(__file__).resolve().parents[3]
    seed = root / "donnees/cache/travel_times.sqlite"
    original = hashlib.sha256(seed.read_bytes()).digest()
    settings = load_settings(root / "code/temps-trajet/config/config_travel_times.yaml")
    settings.shared_cache.path = tmp_path / "cache_trajets.csv"
    settings.runtime.mode = "ign"
    settings.runtime.allow_network = True

    def forbidden(*args, **kwargs):
        pytest.fail("Aucun appel HTTP ne doit être effectué pour EAR 2027")

    monkeypatch.setattr(httpx.Client, "post", forbidden)
    with closing(db.connect_readonly(seed)) as conn:
        cities = db.fetch_cities(conn)
    assert len(cities) == 543
    for _ in range(2):
        report = compute_shared_routes(cities, settings, now=NOW)
        assert report == {
            "candidates": 61140,
            "cached": 61140,
            "missing_or_expired": 0,
            "computed": 0,
            "failed": 0,
        }
    assert hashlib.sha256(seed.read_bytes()).digest() == original


def test_region_cache_is_reused_without_new_call(settings, tmp_path):
    region = tmp_path / "region"
    region.mkdir()
    with SharedRouteCache(region / "cache_2A.csv", None) as cache:
        cache.save(result("2A001", "01001"), now=NOW)
    # Ligne interrompue d'un précalcul en cours : ignorée à la lecture.
    with (region / "cache_2A.csv").open("a", encoding="utf-8") as file:
        file.write("2A001,01001,9")
    settings.shared_cache.region_dir = region

    class Refus:
        def route(self, *args):
            raise AssertionError("aucun appel attendu")

        def close(self):
            pass

    report = compute_shared_routes(CITIES, settings, client=Refus(), now=NOW)
    assert report["missing_or_expired"] == 0 and report["cached"] == 2


def test_newest_route_wins_across_files(settings, tmp_path):
    region = tmp_path / "region"
    region.mkdir()
    with SharedRouteCache(region / "cache_01.csv", None) as cache:
        recent = result()
        cache.save(RouteResult("01001", "2A001", "ok", duration_sec=600, distance_m=9000,
                               resource="bdtopo-osrm"), now=NOW + timedelta(days=1))
    with SharedRouteCache(settings.shared_cache.path, settings.shared_cache.seed_sqlite_path,
                          extra_paths=[region / "cache_01.csv"]) as cache:
        # Le cache principal (graine, NOW) est plus ancien que le recalcul régional.
        assert cache.get("01001", "2A001", now=NOW + timedelta(days=2)).minutes == 10
    assert recent.duration_sec == 90
