from __future__ import annotations

import logging
import re
import sqlite3
from dataclasses import dataclass
from math import inf, isfinite
from pathlib import Path

import numpy as np
import pandas as pd

from travel_times.io_ods import write_ods
from travel_times.sandbox_clustering import ClusterCity, ClusterResult, cluster_map_html

LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class KMeansVersion23juinResult:
    cluster_result: ClusterResult
    inertia: float
    missing_penalty: float
    source: str


def run_kmeans_version23juin_from_db(
    conn: sqlite3.Connection,
    *,
    k: int = 40,
    matrix_path: Path | None = None,
    max_minutes: float | None = None,
    max_iter: int = 50,
    seed: int = 42,
    symmetrize: bool = False,
    missing_penalty_multiplier: float = 10.0,
) -> KMeansVersion23juinResult:
    cities = _fetch_cluster_cities(conn)
    if matrix_path is not None:
        distances = _read_matrix_distances(
            matrix_path,
            max_minutes=max_minutes,
            symmetrize=symmetrize,
        )
        source = str(matrix_path)
    else:
        distances = _fetch_duration_distances(
            conn,
            max_minutes=max_minutes,
            symmetrize=symmetrize,
        )
        source = "sqlite"
    return kmeans_version23juin(
        cities,
        distances,
        k=k,
        max_iter=max_iter,
        seed=seed,
        missing_penalty_multiplier=missing_penalty_multiplier,
        source=source,
    )


def kmeans_version23juin(
    cities: list[ClusterCity],
    distances: dict[tuple[str, str], float],
    *,
    k: int = 40,
    max_iter: int = 50,
    seed: int = 42,
    missing_penalty_multiplier: float = 10.0,
    source: str = "memory",
) -> KMeansVersion23juinResult:
    if k <= 0:
        raise ValueError("k must be strictly positive")
    if k > len(cities):
        raise ValueError("k cannot exceed the number of cities")
    if max_iter <= 0:
        raise ValueError("max_iter must be strictly positive")

    codes = [city.insee_code for city in cities]
    city_by_code = {city.insee_code: city for city in cities}
    features, missing_mask, missing_penalty = _feature_matrix(
        codes,
        distances,
        missing_penalty_multiplier=missing_penalty_multiplier,
    )
    labels, centroids, inertia, iterations = _run_numpy_kmeans(
        features,
        k=k,
        max_iter=max_iter,
        seed=seed,
    )
    representatives = _representatives_from_centroids(codes, features, labels, centroids)
    assignments = _assignments_df(
        codes,
        city_by_code,
        labels,
        representatives,
        distances,
        features,
        centroids,
        missing_mask,
    )
    medoids = [representatives[index] for index in range(k)]
    summary = _summary_df(assignments, medoids, city_by_code)
    summary["method"] = "kmeans_version23juin"
    summary["source"] = source
    summary["missing_penalty_min"] = round(missing_penalty, 2)
    summary["inertia"] = round(inertia, 2)
    return KMeansVersion23juinResult(
        cluster_result=ClusterResult(
            assignments=assignments,
            summary=summary,
            medoids=medoids,
            iterations=iterations,
        ),
        inertia=inertia,
        missing_penalty=missing_penalty,
        source=source,
    )


def export_kmeans_version23juin_result(
    result: KMeansVersion23juinResult,
    output_dir: Path,
    *,
    k: int,
) -> dict[str, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    prefix = f"version23juin_kmeans_k{k}"
    cluster_result = result.cluster_result
    paths = {
        "assignments_csv": output_dir / f"{prefix}_assignments.csv",
        "summary_csv": output_dir / f"{prefix}_summary.csv",
        "ods": output_dir / f"{prefix}.ods",
        "map_html": output_dir / f"{prefix}_map.html",
    }
    cluster_result.assignments.to_csv(paths["assignments_csv"], index=False)
    cluster_result.summary.to_csv(paths["summary_csv"], index=False)
    write_ods(
        paths["ods"],
        {
            "assignments": cluster_result.assignments,
            "summary": cluster_result.summary,
        },
    )
    paths["map_html"].write_text(
        cluster_map_html(
            cluster_result.assignments,
            cluster_result.summary,
            k=k,
            title=f"Version 23 juin - k-means k={k}",
            description=(
                "Chaque commune est representee par son profil de temps de trajet vers "
                "toutes les autres communes. Les trajets manquants sont remplaces par "
                "une forte penalite finie pour permettre le calcul k-means."
            ),
        ),
        encoding="utf-8",
    )
    return paths


def _feature_matrix(
    codes: list[str],
    distances: dict[tuple[str, str], float],
    *,
    missing_penalty_multiplier: float,
) -> tuple[np.ndarray, np.ndarray, float]:
    finite_values = [value for value in distances.values() if isfinite(value)]
    max_finite = max(finite_values, default=1.0)
    missing_penalty = max_finite * missing_penalty_multiplier
    size = len(codes)
    code_index = {code: index for index, code in enumerate(codes)}
    features = np.full((size, size), missing_penalty, dtype=np.float64)
    missing_mask = np.ones((size, size), dtype=bool)
    np.fill_diagonal(features, 0.0)
    np.fill_diagonal(missing_mask, False)
    for (origin, destination), value in distances.items():
        origin_index = code_index.get(origin)
        destination_index = code_index.get(destination)
        if origin_index is None or destination_index is None or not isfinite(value):
            continue
        features[origin_index, destination_index] = float(value)
        missing_mask[origin_index, destination_index] = False
    return features, missing_mask, missing_penalty


def _run_numpy_kmeans(
    features: np.ndarray,
    *,
    k: int,
    max_iter: int,
    seed: int,
) -> tuple[np.ndarray, np.ndarray, float, int]:
    rng = np.random.default_rng(seed)
    centroids = _initial_centroids_kmeans_plus_plus(features, k, rng)
    labels = np.full(features.shape[0], -1, dtype=np.int64)
    inertia = inf
    iterations = 0
    for iteration in range(1, max_iter + 1):
        iterations = iteration
        distances_sq = _squared_distances(features, centroids)
        next_labels = np.argmin(distances_sq, axis=1)
        inertia = float(distances_sq[np.arange(features.shape[0]), next_labels].sum())
        next_centroids = centroids.copy()
        for cluster_id in range(k):
            members = features[next_labels == cluster_id]
            if len(members) == 0:
                farthest = int(np.argmax(np.min(distances_sq, axis=1)))
                next_centroids[cluster_id] = features[farthest]
                next_labels[farthest] = cluster_id
            else:
                next_centroids[cluster_id] = members.mean(axis=0)
        if np.array_equal(next_labels, labels):
            centroids = next_centroids
            labels = next_labels
            break
        centroids = next_centroids
        labels = next_labels
    final_distances_sq = _squared_distances(features, centroids)
    labels = np.argmin(final_distances_sq, axis=1)
    inertia = float(final_distances_sq[np.arange(features.shape[0]), labels].sum())
    return labels, centroids, inertia, iterations


def _initial_centroids_kmeans_plus_plus(
    features: np.ndarray,
    k: int,
    rng: np.random.Generator,
) -> np.ndarray:
    first = int(rng.integers(features.shape[0]))
    centroid_indices = [first]
    closest_sq = _squared_distances(features, features[[first]]).reshape(-1)
    while len(centroid_indices) < k:
        probabilities = closest_sq.copy()
        probabilities[centroid_indices] = 0.0
        total = float(probabilities.sum())
        if total <= 0:
            remaining = [
                index for index in range(features.shape[0]) if index not in centroid_indices
            ]
            next_index = int(rng.choice(remaining))
        else:
            next_index = int(rng.choice(features.shape[0], p=probabilities / total))
        centroid_indices.append(next_index)
        candidate_sq = _squared_distances(features, features[[next_index]]).reshape(-1)
        closest_sq = np.minimum(closest_sq, candidate_sq)
    return features[centroid_indices].copy()


def _squared_distances(features: np.ndarray, centroids: np.ndarray) -> np.ndarray:
    feature_norms = np.sum(features * features, axis=1, keepdims=True)
    centroid_norms = np.sum(centroids * centroids, axis=1)
    distances_sq = feature_norms + centroid_norms - 2.0 * features @ centroids.T
    np.maximum(distances_sq, 0.0, out=distances_sq)
    return distances_sq


def _representatives_from_centroids(
    codes: list[str],
    features: np.ndarray,
    labels: np.ndarray,
    centroids: np.ndarray,
) -> list[str]:
    representatives: list[str] = []
    for cluster_id in range(len(centroids)):
        member_indices = np.where(labels == cluster_id)[0]
        if len(member_indices) == 0:
            nearest_index = int(np.argmin(_squared_distances(features, centroids[[cluster_id]])))
            representatives.append(codes[nearest_index])
            continue
        member_features = features[member_indices]
        distances_sq = _squared_distances(member_features, centroids[[cluster_id]]).reshape(-1)
        representative_index = int(member_indices[int(np.argmin(distances_sq))])
        representatives.append(codes[representative_index])
    return representatives


def _assignments_df(
    codes: list[str],
    city_by_code: dict[str, ClusterCity],
    labels: np.ndarray,
    representatives: list[str],
    distances: dict[tuple[str, str], float],
    features: np.ndarray,
    centroids: np.ndarray,
    missing_mask: np.ndarray,
) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    centroid_distances = np.sqrt(_squared_distances(features, centroids))
    for index, code in enumerate(codes):
        cluster_index = int(labels[index])
        representative = representatives[cluster_index]
        city = city_by_code[code]
        representative_city = city_by_code[representative]
        duration = _distance(distances, code, representative)
        rows.append(
            {
                "insee_code": city.insee_code,
                "name": city.name,
                "commune_type": city.commune_type,
                "lat": city.lat,
                "lon": city.lon,
                "cluster_id": cluster_index + 1,
                "medoid_insee": representative,
                "medoid_name": representative_city.name,
                "medoid_lat": representative_city.lat,
                "medoid_lon": representative_city.lon,
                "duration_to_medoid_min": round(duration, 2) if isfinite(duration) else None,
                "distance_to_centroid": round(float(centroid_distances[index, cluster_index]), 2),
                "missing_profile_count": int(missing_mask[index].sum()),
                "assignment_status": "assigned",
            }
        )
    return pd.DataFrame(rows)


def _summary_df(
    assignments: pd.DataFrame,
    medoids: list[str],
    city_by_code: dict[str, ClusterCity],
) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    for index, medoid in enumerate(medoids, start=1):
        cluster = assignments[assignments["cluster_id"] == index]
        durations = pd.to_numeric(cluster["duration_to_medoid_min"], errors="coerce")
        centroid_distances = pd.to_numeric(cluster["distance_to_centroid"], errors="coerce")
        missing_counts = pd.to_numeric(cluster["missing_profile_count"], errors="coerce")
        medoid_city = city_by_code[medoid]
        rows.append(
            {
                "cluster_id": index,
                "medoid_insee": medoid,
                "medoid_name": medoid_city.name,
                "size": len(cluster),
                "avg_duration_to_medoid_min": round(float(durations.mean()), 2)
                if not durations.dropna().empty
                else None,
                "max_duration_to_medoid_min": round(float(durations.max()), 2)
                if not durations.dropna().empty
                else None,
                "avg_distance_to_centroid": round(float(centroid_distances.mean()), 2)
                if not centroid_distances.dropna().empty
                else None,
                "max_distance_to_centroid": round(float(centroid_distances.max()), 2)
                if not centroid_distances.dropna().empty
                else None,
                "avg_missing_profile_count": round(float(missing_counts.mean()), 2)
                if not missing_counts.dropna().empty
                else None,
                "unassigned_count": 0,
            }
        )
    return pd.DataFrame(rows)


def _fetch_cluster_cities(conn: sqlite3.Connection) -> list[ClusterCity]:
    rows = conn.execute(
        """
        SELECT insee_code, name, commune_type, lat, lon
        FROM cities
        ORDER BY name, insee_code
        """
    ).fetchall()
    return [
        ClusterCity(
            insee_code=row["insee_code"],
            name=row["name"],
            commune_type=row["commune_type"],
            lat=row["lat"],
            lon=row["lon"],
        )
        for row in rows
    ]


def _fetch_duration_distances(
    conn: sqlite3.Connection,
    *,
    max_minutes: float | None,
    symmetrize: bool,
) -> dict[tuple[str, str], float]:
    query = """
        SELECT origin_insee, destination_insee, duration_sec
        FROM travel_times
        WHERE route_status = 'ok'
          AND duration_sec IS NOT NULL
    """
    params: list[float] = []
    if max_minutes is not None:
        query += " AND duration_sec <= ?"
        params.append(max_minutes * 60)
    rows = conn.execute(query, params).fetchall()
    distances: dict[tuple[str, str], float] = {}
    for row in rows:
        minutes = float(row["duration_sec"]) / 60.0
        _set_min_distance(distances, row["origin_insee"], row["destination_insee"], minutes)
        if symmetrize:
            _set_min_distance(distances, row["destination_insee"], row["origin_insee"], minutes)
    return distances


def _read_matrix_distances(
    matrix_path: Path,
    *,
    max_minutes: float | None,
    symmetrize: bool,
) -> dict[tuple[str, str], float]:
    if not matrix_path.exists():
        raise ValueError(f"Matrix file not found: {matrix_path}")
    matrix = pd.read_excel(matrix_path, engine="odf", dtype=object)
    if matrix.empty:
        raise ValueError(f"Matrix file is empty: {matrix_path}")
    destination_codes = {
        column: _code_from_matrix_label(str(column)) for column in matrix.columns[1:]
    }
    distances: dict[tuple[str, str], float] = {}
    for row in matrix.itertuples(index=False, name=None):
        origin = _code_from_matrix_label(str(row[0]))
        if origin is None:
            continue
        for raw_value, destination in zip(row[1:], destination_codes.values(), strict=False):
            if destination is None:
                continue
            if pd.isna(raw_value) or raw_value == "":
                continue
            minutes = float(raw_value)
            if max_minutes is not None and minutes > max_minutes:
                continue
            _set_min_distance(distances, origin, destination, minutes)
            if symmetrize:
                _set_min_distance(distances, destination, origin, minutes)
    return distances


def _code_from_matrix_label(label: str) -> str | None:
    match = re.search(r"\(([^()]+)\)\s*$", label)
    if not match:
        return None
    return match.group(1).strip()


def _set_min_distance(
    distances: dict[tuple[str, str], float],
    origin: str,
    destination: str,
    value: float,
) -> None:
    key = (origin, destination)
    current = distances.get(key, inf)
    if value < current:
        distances[key] = value


def _distance(distances: dict[tuple[str, str], float], origin: str, destination: str) -> float:
    if origin == destination:
        return 0.0
    return distances.get((origin, destination), inf)
