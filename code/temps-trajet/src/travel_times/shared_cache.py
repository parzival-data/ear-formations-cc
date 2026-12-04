"""Cache CSV durable des trajets IGN, indépendant de l'année de campagne."""

from __future__ import annotations

import csv
import io
import math
import os
import sqlite3
import tempfile
import threading
from collections.abc import Iterable
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from travel_times.models import RouteResult

FIELDS = ("origine", "destination", "minutes", "km", "date_calcul", "source")
SOURCE = "ign-geoplateforme/bdtopo-osrm/car/fastest"


def parse_date(value: str) -> datetime:
    date = datetime.fromisoformat(value)
    if date.tzinfo is None:
        raise ValueError("La date du trajet doit inclure son fuseau horaire")
    return date.astimezone(UTC)


@dataclass(frozen=True)
class CachedRoute:
    origin: str
    destination: str
    minutes: float
    km: float
    calculated_at: str
    source: str = SOURCE

    def __post_init__(self) -> None:
        if not self.origin or not self.destination or self.source != SOURCE:
            raise ValueError("Identifiants ou source de trajet invalides")
        if not all(math.isfinite(x) and x >= 0 for x in (self.minutes, self.km)):
            raise ValueError("Duree et distance doivent etre finies et positives ou nulles")
        parse_date(self.calculated_at)

    def values(self) -> tuple:
        return (
            self.origin,
            self.destination,
            self.minutes,
            self.km,
            self.calculated_at,
            self.source,
        )

    def fresh(self, now: datetime, years: int) -> bool:
        try:
            cutoff = now.replace(year=now.year - years)
        except ValueError:  # 29 février vers une année non bissextile
            cutoff = now.replace(year=now.year - years, day=28)
        return cutoff <= parse_date(self.calculated_at) <= now


def read_cache_rows(path: Path, *, tolerant: bool = False) -> dict[tuple[str, str], CachedRoute]:
    """Lit un journal de cache ; la dernière ligne d'une paire fait foi.

    ``tolerant`` ignore une dernière ligne incomplète (cache d'un autre
    processus lu sans verrou, par exemple pendant un précalcul).
    """
    text = path.read_text(encoding="utf-8")
    if tolerant and text and not text.endswith("\n"):
        text = text[: text.rfind("\n") + 1]
    rows: dict[tuple[str, str], CachedRoute] = {}
    reader = csv.DictReader(io.StringIO(text, newline=""))
    if reader.fieldnames != list(FIELDS):
        raise ValueError(f"Colonnes du cache de trajets invalides : {path}")
    for row in reader:
        if None in row or any(value is None for value in row.values()):
            raise ValueError("Ligne de cache incomplete")
        route = CachedRoute(
            row["origine"],
            row["destination"],
            float(row["minutes"]),
            float(row["km"]),
            row["date_calcul"],
            row["source"],
        )
        rows[(route.origin, route.destination)] = route
    return rows


def merge_latest(
    rows: dict[tuple[str, str], CachedRoute], new: dict[tuple[str, str], CachedRoute]
) -> None:
    """Fusionne deux caches : pour une paire, le calcul le plus récent fait foi.

    Un recalcul forcé (route modifiée) peut ainsi être écrit dans le cache
    régional et l'emporter sur une ligne plus ancienne du cache principal.
    """
    for key, route in new.items():
        old = rows.get(key)
        if old is None or parse_date(route.calculated_at) >= parse_date(old.calculated_at):
            rows[key] = route


class SharedRouteCache:
    """Journal CSV append-only : dernière ligne par paire orientée faisant foi.

    Chaque ajout est flushé et fsyncé avant de retourner. Un verrou SQLite
    auxiliaire exclut un second processus sur le même cache, et est libéré
    par le système en cas de mort du processus. Aucun verrou périmé à retirer.
    Une dernière ligne incomplète après interruption est tronquée à la reprise.
    Les autres corruptions provoquent un échec explicite, jamais un recalcul.
    """

    def __init__(
        self,
        path: Path,
        seed: Path | None,
        *,
        max_age_years: int = 5,
        extra_paths: Iterable[Path] = (),
    ) -> None:
        if max_age_years < 1:
            raise ValueError("max_age_years doit etre positif")
        self.path = path.resolve()
        self.seed = seed.resolve() if seed is not None else None
        # Caches en lecture seule (précalcul régional), lus avant le principal.
        resolved = (Path(p).resolve() for p in extra_paths)
        self.extra_paths = [p for p in resolved if p != self.path]
        self.max_age_years = max_age_years
        self.rows: dict[tuple[str, str], CachedRoute] = {}
        self.mutex = threading.Lock()
        self.guard: sqlite3.Connection | None = None

    def __enter__(self) -> SharedRouteCache:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.guard = sqlite3.connect(str(self.path) + ".lock.sqlite", timeout=0)
        try:
            self.guard.execute("BEGIN EXCLUSIVE")
            if not self.path.exists():
                self._seed()
            self._read()
            return self
        except BaseException:
            self.guard.close()
            self.guard = None
            raise

    def __exit__(self, *exc) -> None:
        if self.guard is not None:
            self.guard.close()
            self.guard = None

    def _seed(self) -> None:
        # mode=ro évite de créer ou de modifier la base historique par erreur.
        imported: list[CachedRoute] = []
        if self.seed is None or not self.seed.exists():
            self._write_rows(imported)
            return
        with closing(sqlite3.connect(self.seed.as_uri() + "?mode=ro", uri=True)) as conn:
            for origin, destination, seconds, metres, date in conn.execute(
                "SELECT origin_insee, destination_insee, duration_sec, distance_m, computed_at "
                "FROM travel_times WHERE route_status='ok' AND mode='car' "
                "AND engine='ign-geoplateforme' AND resource='bdtopo-osrm' "
                "ORDER BY origin_insee, destination_insee"
            ):
                if seconds is None or metres is None:
                    continue
                imported.append(CachedRoute(origin, destination, seconds / 60, metres / 1000, date))
        self._write_rows(imported)

    def _write_rows(self, imported: list[CachedRoute]) -> None:
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", newline="", dir=self.path.parent, delete=False
            ) as file:
                temporary = Path(file.name)
                writer = csv.writer(file, lineterminator="\n")
                writer.writerow(FIELDS)
                writer.writerows(row.values() for row in imported)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, self.path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def _read(self) -> None:
        # Une ligne n'est acquittée qu'après écriture de son retour à la ligne.
        with self.path.open("r+b") as file:
            data = file.read()
            if data and not data.endswith(b"\n"):
                end = data.rfind(b"\n") + 1
                if not end:
                    raise ValueError("En-tete du cache incomplet")
                file.truncate(end)
                file.flush()
                os.fsync(file.fileno())
        for extra in self.extra_paths:
            if extra.exists():
                merge_latest(self.rows, read_cache_rows(extra, tolerant=True))
        merge_latest(self.rows, read_cache_rows(self.path))

    def get(self, origin: str, destination: str, *, now: datetime) -> CachedRoute | None:
        row = self.rows.get((origin, destination))
        return row if row and row.fresh(now, self.max_age_years) else None

    def save(self, result: RouteResult, *, now: datetime) -> bool:
        """Ne mémorise comme réutilisables que les succès IGN complets."""
        if self.guard is None:
            raise RuntimeError("Le cache doit etre ouvert sous verrou")
        if result.route_status != "ok" or result.duration_sec is None or result.distance_m is None:
            return False
        if (result.engine, result.resource, result.mode) != (
            "ign-geoplateforme",
            "bdtopo-osrm",
            "car",
        ):
            raise ValueError("Le cache commun accepte seulement les trajets IGN voiture")
        row = CachedRoute(
            result.origin_insee,
            result.destination_insee,
            result.duration_sec / 60,
            result.distance_m / 1000,
            now.astimezone(UTC).isoformat(),
        )
        with self.mutex:
            with self.path.open("a", encoding="utf-8", newline="") as file:
                csv.writer(file, lineterminator="\n").writerow(row.values())
                file.flush()
                os.fsync(file.fileno())
            self.rows[(row.origin, row.destination)] = row
        return True
