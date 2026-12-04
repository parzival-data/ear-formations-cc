from __future__ import annotations

import json
import logging
import random
import sqlite3
from dataclasses import dataclass
from math import inf, isfinite
from numbers import Integral, Real
from pathlib import Path

import pandas as pd

from travel_times.io_ods import write_ods

LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class ClusterCity:
    insee_code: str
    name: str
    commune_type: str
    lat: float | None = None
    lon: float | None = None


@dataclass(frozen=True)
class ClusterResult:
    assignments: pd.DataFrame
    summary: pd.DataFrame
    medoids: list[str]
    iterations: int


def run_kmedoids_from_db(
    conn: sqlite3.Connection,
    *,
    k: int,
    max_minutes: float | None = None,
    max_iter: int = 30,
    seed: int = 42,
    symmetrize: bool = True,
    missing_penalty_multiplier: float = 10.0,
) -> ClusterResult:
    cities = _fetch_cluster_cities(conn)
    if k <= 0:
        raise ValueError("k must be strictly positive")
    if k > len(cities):
        raise ValueError("k cannot exceed the number of cities")
    distances = _fetch_duration_distances(conn, max_minutes=max_minutes, symmetrize=symmetrize)
    return kmedoids_travel_times(
        cities,
        distances,
        k=k,
        max_iter=max_iter,
        seed=seed,
        missing_penalty_multiplier=missing_penalty_multiplier,
    )


def run_pc_capacity_clustering_from_db(
    conn: sqlite3.Connection,
    *,
    max_cluster_size: int = 15,
    max_clusters: int = 50,
    k: int | None = None,
    max_minutes: float | None = None,
    max_iter: int = 30,
    seed: int = 42,
    symmetrize: bool = True,
    missing_penalty_multiplier: float = 10.0,
) -> ClusterResult:
    if max_cluster_size <= 0:
        raise ValueError("max_cluster_size must be strictly positive")
    if max_clusters <= 0:
        raise ValueError("max_clusters must be strictly positive")
    cities = [city for city in _fetch_cluster_cities(conn) if city.commune_type == "PC"]
    if not cities:
        raise ValueError("No PC city available for clustering")
    cluster_count = k or min(max_clusters, len(cities))
    if cluster_count <= 0:
        raise ValueError("k must be strictly positive")
    if cluster_count > max_clusters:
        raise ValueError("k cannot exceed max_clusters")
    if cluster_count > len(cities):
        raise ValueError("k cannot exceed the number of PC cities")
    if cluster_count * max_cluster_size < len(cities):
        raise ValueError("cluster capacity must cover all PC cities")
    distances = _fetch_duration_distances(conn, max_minutes=max_minutes, symmetrize=symmetrize)
    return capacitated_kmedoids_travel_times(
        cities,
        distances,
        k=cluster_count,
        max_cluster_size=max_cluster_size,
        max_iter=max_iter,
        seed=seed,
        missing_penalty_multiplier=missing_penalty_multiplier,
    )


def run_pc_capacity_clustering_with_tpc_fill_from_db(
    conn: sqlite3.Connection,
    *,
    max_cluster_size: int = 15,
    max_clusters: int = 50,
    k: int | None = None,
    fill_max_minutes: float,
    max_minutes: float | None = None,
    max_iter: int = 30,
    seed: int = 42,
    symmetrize: bool = True,
    missing_penalty_multiplier: float = 10.0,
) -> ClusterResult:
    if fill_max_minutes <= 0:
        raise ValueError("fill_max_minutes must be strictly positive")
    pc_result = run_pc_capacity_clustering_from_db(
        conn,
        max_cluster_size=max_cluster_size,
        max_clusters=max_clusters,
        k=k,
        max_minutes=max_minutes,
        max_iter=max_iter,
        seed=seed,
        symmetrize=symmetrize,
        missing_penalty_multiplier=missing_penalty_multiplier,
    )
    distances = _fetch_duration_distances(conn, max_minutes=None, symmetrize=symmetrize)
    tpc_cities = [city for city in _fetch_cluster_cities(conn) if city.commune_type == "TPC"]
    assignments = fill_clusters_with_tpc(
        pc_result.assignments,
        pc_result.medoids,
        tpc_cities,
        distances,
        max_cluster_size=max_cluster_size,
        fill_max_minutes=fill_max_minutes,
    )
    city_by_code = {
        city.insee_code: city
        for city in [
            *_fetch_cluster_cities_from_assignments(pc_result.assignments),
            *tpc_cities,
        ]
    }
    summary = _summary_df(assignments, pc_result.medoids, city_by_code)
    summary["max_cluster_size"] = max_cluster_size
    summary["fill_max_minutes"] = fill_max_minutes
    return ClusterResult(
        assignments=assignments,
        summary=summary,
        medoids=pc_result.medoids,
        iterations=pc_result.iterations,
    )


def run_balanced_pc_tpc_clustering_from_db(
    conn: sqlite3.Connection,
    *,
    max_cluster_size: int = 12,
    min_cluster_size: int = 5,
    overflow_allowance: int = 3,
    max_clusters: int = 50,
    extra_tpc_clusters: int = 5,
    k: int | None = None,
    fill_max_minutes: float = 60.0,
    max_minutes: float | None = None,
    max_iter: int = 30,
    seed: int = 42,
    symmetrize: bool = True,
    missing_penalty_multiplier: float = 10.0,
) -> ClusterResult:
    if min_cluster_size <= 0:
        raise ValueError("min_cluster_size must be strictly positive")
    if max_cluster_size < min_cluster_size:
        raise ValueError("max_cluster_size must be greater than or equal to min_cluster_size")
    if overflow_allowance < 0:
        raise ValueError("overflow_allowance cannot be negative")
    if extra_tpc_clusters < 0:
        raise ValueError("extra_tpc_clusters cannot be negative")
    if fill_max_minutes <= 0:
        raise ValueError("fill_max_minutes must be strictly positive")

    all_cities = _fetch_cluster_cities(conn)
    pc_cities = [city for city in all_cities if city.commune_type == "PC"]
    tpc_cities = [city for city in all_cities if city.commune_type == "TPC"]
    if not pc_cities:
        raise ValueError("No PC city available for clustering")

    distances = _fetch_duration_distances(conn, max_minutes=max_minutes, symmetrize=symmetrize)
    fill_distances = _fetch_duration_distances(conn, max_minutes=None, symmetrize=symmetrize)
    hard_max_size = max_cluster_size + overflow_allowance
    if k is not None:
        k_values = [k]
    else:
        min_k = max(1, (len(pc_cities) + max_cluster_size - 1) // max_cluster_size)
        max_k = min(max_clusters, len(pc_cities))
        k_values = list(range(max_k, min_k - 1, -1))

    best_result: ClusterResult | None = None
    best_score: tuple[float, ...] | None = None
    city_by_code = {city.insee_code: city for city in all_cities}
    for index, cluster_count in enumerate(k_values):
        try:
            pc_result = capacitated_kmedoids_travel_times(
                pc_cities,
                distances,
                k=cluster_count,
                max_cluster_size=max_cluster_size,
                max_iter=max_iter,
                seed=seed + index,
                missing_penalty_multiplier=missing_penalty_multiplier,
            )
        except ValueError:
            continue
        assignments = fill_clusters_with_tpc(
            pc_result.assignments,
            pc_result.medoids,
            tpc_cities,
            fill_distances,
            max_cluster_size=max_cluster_size,
            fill_max_minutes=fill_max_minutes,
        )
        medoids = pc_result.medoids.copy()
        assignments, medoids = _add_tpc_only_clusters(
            assignments,
            medoids,
            tpc_cities,
            fill_distances,
            max_extra_clusters=extra_tpc_clusters,
            min_cluster_size=min_cluster_size,
            max_cluster_size=max_cluster_size,
            fill_max_minutes=fill_max_minutes,
        )
        assignments, medoids = _balance_small_clusters(
            assignments,
            medoids,
            fill_distances,
            min_cluster_size=min_cluster_size,
            max_cluster_size=max_cluster_size,
            hard_max_size=hard_max_size,
            move_max_minutes=fill_max_minutes,
        )
        summary = _summary_df(assignments, medoids, city_by_code)
        summary["min_cluster_size"] = min_cluster_size
        summary["max_cluster_size"] = max_cluster_size
        summary["hard_max_cluster_size"] = hard_max_size
        summary["fill_max_minutes"] = fill_max_minutes
        summary["tested_k"] = cluster_count
        result = ClusterResult(
            assignments=assignments,
            summary=summary,
            medoids=medoids,
            iterations=pc_result.iterations,
        )
        score = _balanced_score(result, min_cluster_size, max_cluster_size, hard_max_size)
        if best_score is None or score < best_score:
            best_score = score
            best_result = result

    if best_result is None:
        raise ValueError("No balanced clustering candidate could be built")
    return best_result


def kmedoids_travel_times(
    cities: list[ClusterCity],
    distances: dict[tuple[str, str], float],
    *,
    k: int,
    max_iter: int = 30,
    seed: int = 42,
    missing_penalty_multiplier: float = 10.0,
) -> ClusterResult:
    rng = random.Random(seed)
    codes = [city.insee_code for city in cities]
    city_by_code = {city.insee_code: city for city in cities}
    finite_values = [value for value in distances.values() if isfinite(value)]
    max_finite = max(finite_values, default=1.0)
    missing_penalty = max_finite * missing_penalty_multiplier

    medoids = _initial_medoids(codes, distances, k, rng)
    assignments: dict[str, str | None] = {}
    iterations = 0
    for iteration in range(1, max_iter + 1):
        iterations = iteration
        assignments = _assign_to_medoids(codes, medoids, distances)
        new_medoids = _update_medoids(codes, assignments, medoids, distances, missing_penalty)
        if new_medoids == medoids:
            break
        medoids = new_medoids

    assignments = _assign_to_medoids(codes, medoids, distances)
    assignment_df = _assignments_df(codes, city_by_code, medoids, assignments, distances)
    summary_df = _summary_df(assignment_df, medoids, city_by_code)
    return ClusterResult(
        assignments=assignment_df,
        summary=summary_df,
        medoids=medoids,
        iterations=iterations,
    )


def capacitated_kmedoids_travel_times(
    cities: list[ClusterCity],
    distances: dict[tuple[str, str], float],
    *,
    k: int,
    max_cluster_size: int,
    max_iter: int = 30,
    seed: int = 42,
    missing_penalty_multiplier: float = 10.0,
) -> ClusterResult:
    rng = random.Random(seed)
    codes = [city.insee_code for city in cities]
    city_by_code = {city.insee_code: city for city in cities}
    finite_values = [value for value in distances.values() if isfinite(value)]
    max_finite = max(finite_values, default=1.0)
    missing_penalty = max_finite * missing_penalty_multiplier

    medoids = _initial_medoids(codes, distances, k, rng)
    assignments: dict[str, str | None] = {}
    iterations = 0
    for iteration in range(1, max_iter + 1):
        iterations = iteration
        assignments = _assign_to_medoids_with_capacity(
            codes,
            medoids,
            distances,
            max_cluster_size=max_cluster_size,
        )
        new_medoids = _update_medoids(codes, assignments, medoids, distances, missing_penalty)
        if new_medoids == medoids:
            break
        medoids = new_medoids

    assignments = _assign_to_medoids_with_capacity(
        codes,
        medoids,
        distances,
        max_cluster_size=max_cluster_size,
    )
    assignment_df = _assignments_df(codes, city_by_code, medoids, assignments, distances)
    summary_df = _summary_df(assignment_df, medoids, city_by_code)
    summary_df["max_cluster_size"] = max_cluster_size
    return ClusterResult(
        assignments=assignment_df,
        summary=summary_df,
        medoids=medoids,
        iterations=iterations,
    )


def export_cluster_result(result: ClusterResult, output_dir: Path, *, k: int) -> dict[str, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    prefix = f"clusters_k{k}"
    paths = {
        "assignments_csv": output_dir / f"{prefix}_assignments.csv",
        "summary_csv": output_dir / f"{prefix}_summary.csv",
        "ods": output_dir / f"{prefix}.ods",
        "map_html": output_dir / f"{prefix}_map.html",
    }
    result.assignments.to_csv(paths["assignments_csv"], index=False)
    result.summary.to_csv(paths["summary_csv"], index=False)
    write_ods(
        paths["ods"],
        {
            "assignments": result.assignments,
            "summary": result.summary,
        },
    )
    paths["map_html"].write_text(
        cluster_map_html(result.assignments, result.summary, k=k),
        encoding="utf-8",
    )
    return paths


def export_pc_capacity_cluster_result(
    conn: sqlite3.Connection,
    result: ClusterResult,
    output_dir: Path,
    *,
    max_cluster_size: int,
) -> dict[str, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    k = len(result.medoids)
    prefix = f"pc_clusters_k{k}_max{max_cluster_size}"
    context_communes = _context_cities_df(conn, commune_type="TPC")
    map_assignments = _assignments_with_context(result.assignments, context_communes)
    paths = {
        "assignments_csv": output_dir / f"{prefix}_assignments.csv",
        "summary_csv": output_dir / f"{prefix}_summary.csv",
        "context_communes_csv": output_dir / f"{prefix}_context_communes.csv",
        "ods": output_dir / f"{prefix}.ods",
        "map_html": output_dir / f"{prefix}_map.html",
    }
    result.assignments.to_csv(paths["assignments_csv"], index=False)
    result.summary.to_csv(paths["summary_csv"], index=False)
    context_communes.to_csv(paths["context_communes_csv"], index=False)
    write_ods(
        paths["ods"],
        {
            "pc_assignments": result.assignments,
            "summary": result.summary,
            "context_communes": context_communes,
        },
    )
    paths["map_html"].write_text(
        cluster_map_html(
            map_assignments,
            result.summary,
            k=k,
            title=f"Clusters PC max {max_cluster_size}",
            description=(
                "Clustering calcule uniquement sur les PC. "
                "Les communes contexte sont affichees en gris."
            ),
        ),
        encoding="utf-8",
    )
    return paths


def export_pc_tpc_fill_cluster_result(
    result: ClusterResult,
    output_dir: Path,
    *,
    max_cluster_size: int,
    fill_max_minutes: float,
) -> dict[str, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    k = len(result.medoids)
    fill_label = _threshold_label(fill_max_minutes)
    prefix = f"pc_tpc_fill_k{k}_max{max_cluster_size}_fill{fill_label}min"
    paths = {
        "assignments_csv": output_dir / f"{prefix}_assignments.csv",
        "summary_csv": output_dir / f"{prefix}_summary.csv",
        "ods": output_dir / f"{prefix}.ods",
        "map_html": output_dir / f"{prefix}_map.html",
    }
    result.assignments.to_csv(paths["assignments_csv"], index=False)
    result.summary.to_csv(paths["summary_csv"], index=False)
    write_ods(
        paths["ods"],
        {
            "assignments": result.assignments,
            "summary": result.summary,
        },
    )
    paths["map_html"].write_text(
        cluster_map_html(
            result.assignments,
            result.summary,
            k=k,
            title=f"Clusters PC + TPC max {max_cluster_size}",
            description=(
                "Clusters construits sur les PC, puis remplis avec des TPC "
                f"a {fill_max_minutes:g} minutes maximum du medoide."
            ),
        ),
        encoding="utf-8",
    )
    return paths


def export_balanced_pc_tpc_cluster_result(
    result: ClusterResult,
    output_dir: Path,
    *,
    max_cluster_size: int,
    min_cluster_size: int,
    fill_max_minutes: float,
) -> dict[str, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    k = len(result.medoids)
    fill_label = _threshold_label(fill_max_minutes)
    prefix = (
        f"pc_tpc_balanced_k{k}_min{min_cluster_size}_"
        f"max{max_cluster_size}_fill{fill_label}min"
    )
    paths = {
        "assignments_csv": output_dir / f"{prefix}_assignments.csv",
        "summary_csv": output_dir / f"{prefix}_summary.csv",
        "ods": output_dir / f"{prefix}.ods",
        "map_html": output_dir / f"{prefix}_map.html",
    }
    result.assignments.to_csv(paths["assignments_csv"], index=False)
    result.summary.to_csv(paths["summary_csv"], index=False)
    write_ods(
        paths["ods"],
        {
            "assignments": result.assignments,
            "summary": result.summary,
        },
    )
    paths["map_html"].write_text(
        cluster_map_html(
            result.assignments,
            result.summary,
            k=k,
            title=f"Clusters equilibres PC + TPC max {max_cluster_size}",
            description=(
                "Clusters PC remplis avec certaines TPC, puis equilibres "
                f"entre {min_cluster_size} et {max_cluster_size} communes si possible."
            ),
        ),
        encoding="utf-8",
    )
    return paths


def cluster_map_html(
    assignments: pd.DataFrame,
    summary: pd.DataFrame,
    *,
    k: int,
    title: str | None = None,
    description: str | None = None,
) -> str:
    points = _cluster_points(assignments)
    bounds = _map_bounds(points)
    points_json = json.dumps(points, ensure_ascii=False)
    summary_json = json.dumps(_cluster_summary_rows(summary), ensure_ascii=False)
    page_title = title or f"Clusters k={k}"
    description_text = description or (
        "Fond de carte IGN Plan via la Geoplateforme. Utiliser les boutons, "
        "la molette ou le glisser-deposer pour zoomer et se deplacer."
    )
    return f"""<!doctype html>
<html lang="fr">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{page_title} - travel-times-rhone-alpes</title>
  <style>
    html, body {{ height: 100%; margin: 0; }}
    body {{
      font-family: Arial, sans-serif;
      background: #f8fafc;
      color: #0f172a;
      overflow: hidden;
    }}
    #mapRoot {{
      position: relative;
      width: 100vw;
      height: 100vh;
      overflow: hidden;
      cursor: grab;
      background: #dbeafe;
    }}
    #mapRoot.dragging {{ cursor: grabbing; }}
    #tileLayer {{
      position: absolute;
      inset: 0;
      overflow: hidden;
    }}
    .tile {{
      position: absolute;
      width: 256px;
      height: 256px;
      user-select: none;
      pointer-events: none;
    }}
    #map {{
      position: absolute;
      inset: 0;
      width: 100%;
      height: 100%;
      display: block;
      pointer-events: auto;
    }}
    .toolbar {{
      position: absolute;
      z-index: 1000;
      top: 12px;
      left: 12px;
      display: flex;
      gap: 6px;
      background: rgba(255, 255, 255, 0.94);
      border: 1px solid #cbd5e1;
      box-shadow: 0 10px 30px rgba(15, 23, 42, 0.14);
      padding: 6px;
    }}
    .toolbar button {{
      min-width: 34px;
      height: 32px;
      border: 1px solid #cbd5e1;
      background: #ffffff;
      color: #0f172a;
      font-size: 14px;
      cursor: pointer;
    }}
    .toolbar button:hover {{ background: #f1f5f9; }}
    .panel {{
      position: absolute;
      z-index: 1000;
      top: 12px;
      right: 12px;
      max-width: 340px;
      max-height: calc(100vh - 48px);
      overflow: auto;
      background: rgba(255, 255, 255, 0.94);
      border: 1px solid #cbd5e1;
      box-shadow: 0 10px 30px rgba(15, 23, 42, 0.18);
      padding: 12px;
      font-size: 13px;
    }}
    .panel h1 {{ font-size: 16px; margin: 0 0 8px; }}
    .panel p {{ margin: 6px 0 10px; }}
    .legend-row {{
      display: grid;
      grid-template-columns: 14px 1fr;
      gap: 8px;
      align-items: center;
      margin: 6px 0;
    }}
    .swatch {{ width: 12px; height: 12px; border-radius: 50%; }}
    .muted {{ color: #475569; }}
    .tooltip {{
      position: absolute;
      z-index: 1001;
      pointer-events: none;
      background: rgba(15, 23, 42, 0.94);
      color: #fff;
      padding: 8px 10px;
      border-radius: 4px;
      font-size: 12px;
      line-height: 1.35;
      max-width: 280px;
      display: none;
    }}
    .attribution {{
      position: absolute;
      z-index: 1000;
      left: 12px;
      bottom: 12px;
      background: rgba(255, 255, 255, 0.88);
      border: 1px solid #cbd5e1;
      padding: 5px 7px;
      font-size: 11px;
      color: #334155;
    }}
  </style>
</head>
<body>
  <div id="mapRoot">
    <div id="tileLayer" aria-hidden="true"></div>
    <svg id="map" role="img" aria-label="Carte des clusters"></svg>
  </div>
  <div class="toolbar" aria-label="Controles de carte">
    <button id="zoomIn" type="button" title="Zoomer">+</button>
    <button id="zoomOut" type="button" title="Dezoomer">-</button>
    <button id="resetView" type="button" title="Recentrer">Reset</button>
  </div>
  <div class="panel">
    <h1>{page_title}</h1>
    <p class="muted">
      {description_text}
    </p>
    <p class="muted">
      Couleurs = clusters. Gros points = medoides. Max = temps maximal vers le medoide.
    </p>
    <div id="legend"></div>
  </div>
  <div class="attribution">Fond cartographique : IGN / Geoplateforme</div>
  <div id="tooltip" class="tooltip"></div>
  <script>
    const points = {points_json};
    const summary = {summary_json};
    const bounds = {json.dumps(bounds)};
    const palette = [
      "#2563eb", "#dc2626", "#16a34a", "#ca8a04", "#9333ea", "#0891b2",
      "#db2777", "#65a30d", "#ea580c", "#4f46e5", "#0f766e", "#be123c",
      "#7c3aed", "#0284c7", "#a16207", "#15803d", "#c2410c", "#64748b"
    ];

    const mapRoot = document.getElementById("mapRoot");
    const tileLayer = document.getElementById("tileLayer");
    const svg = document.getElementById("map");
    const tooltip = document.getElementById("tooltip");
    const ns = "http://www.w3.org/2000/svg";
    const tileSize = 256;
    const minZoom = 6;
    const maxZoom = 14;
    const tileUrlTemplate = "https://data.geopf.fr/wmts"
      + "?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0"
      + "&LAYER=GEOGRAPHICALGRIDSYSTEMS.PLANIGNV2"
      + "&STYLE=normal&FORMAT=image/png&TILEMATRIXSET=PM"
      + "&TILEMATRIX={{z}}&TILEROW={{y}}&TILECOL={{x}}";
    let mapZoom = 9;
    let centerLon = (bounds.min_lon + bounds.max_lon) / 2;
    let centerLat = (bounds.min_lat + bounds.max_lat) / 2;
    let initialZoom = mapZoom;
    let initialCenter = {{ lon: centerLon, lat: centerLat }};
    let isDragging = false;
    let dragStart = {{ x: 0, y: 0 }};
    let dragCenter = {{ lon: centerLon, lat: centerLat }};

    function clamp(value, min, max) {{
      return Math.min(Math.max(value, min), max);
    }}

    function lonLatToWorld(lon, lat, zoom) {{
      const scale = tileSize * 2 ** zoom;
      const clippedLat = clamp(lat, -85.05112878, 85.05112878);
      const sinLat = Math.sin((clippedLat * Math.PI) / 180);
      return {{
        x: ((lon + 180) / 360) * scale,
        y: (0.5 - Math.log((1 + sinLat) / (1 - sinLat)) / (4 * Math.PI)) * scale,
      }};
    }}

    function worldToLonLat(x, y, zoom) {{
      const scale = tileSize * 2 ** zoom;
      const lon = (x / scale) * 360 - 180;
      const n = Math.PI - (2 * Math.PI * y) / scale;
      const lat = (180 / Math.PI) * Math.atan(Math.sinh(n));
      return {{ lon, lat }};
    }}

    function project(point) {{
      const width = mapRoot.clientWidth || window.innerWidth;
      const height = mapRoot.clientHeight || window.innerHeight;
      const center = lonLatToWorld(centerLon, centerLat, mapZoom);
      const projected = lonLatToWorld(point.lon, point.lat, mapZoom);
      return [
        width / 2 + projected.x - center.x,
        height / 2 + projected.y - center.y,
      ];
    }}

    function screenToLonLat(clientX, clientY, zoom = mapZoom) {{
      const rect = mapRoot.getBoundingClientRect();
      const width = mapRoot.clientWidth || window.innerWidth;
      const height = mapRoot.clientHeight || window.innerHeight;
      const x = clientX - rect.left;
      const y = clientY - rect.top;
      const center = lonLatToWorld(centerLon, centerLat, zoom);
      return worldToLonLat(center.x + x - width / 2, center.y + y - height / 2, zoom);
    }}

    function setCenterFromScreenAnchor(anchor, clientX, clientY, zoom) {{
      const rect = mapRoot.getBoundingClientRect();
      const width = mapRoot.clientWidth || window.innerWidth;
      const height = mapRoot.clientHeight || window.innerHeight;
      const x = clientX - rect.left;
      const y = clientY - rect.top;
      const anchorWorld = lonLatToWorld(anchor.lon, anchor.lat, zoom);
      const centerWorld = {{
        x: anchorWorld.x - x + width / 2,
        y: anchorWorld.y - y + height / 2,
      }};
      const center = worldToLonLat(centerWorld.x, centerWorld.y, zoom);
      centerLon = center.lon;
      centerLat = center.lat;
    }}

    function zoomAt(delta, clientX, clientY) {{
      const nextZoom = clamp(mapZoom + delta, minZoom, maxZoom);
      if (nextZoom === mapZoom) {{
        return;
      }}
      const anchor = screenToLonLat(clientX, clientY);
      mapZoom = nextZoom;
      setCenterFromScreenAnchor(anchor, clientX, clientY, mapZoom);
      draw();
    }}

    function zoomCenter(delta) {{
      const rect = mapRoot.getBoundingClientRect();
      zoomAt(delta, rect.left + rect.width / 2, rect.top + rect.height / 2);
    }}

    function resetView() {{
      mapZoom = initialZoom;
      centerLon = initialCenter.lon;
      centerLat = initialCenter.lat;
      draw();
    }}

    function tileUrl(x, y, z) {{
      return tileUrlTemplate
        .replace("{{z}}", String(z))
        .replace("{{y}}", String(y))
        .replace("{{x}}", String(x));
    }}

    function drawTiles() {{
      tileLayer.innerHTML = "";
      const width = mapRoot.clientWidth || window.innerWidth;
      const height = mapRoot.clientHeight || window.innerHeight;
      const center = lonLatToWorld(centerLon, centerLat, mapZoom);
      const topLeft = {{
        x: center.x - width / 2,
        y: center.y - height / 2,
      }};
      const firstTileX = Math.floor(topLeft.x / tileSize) - 1;
      const firstTileY = Math.floor(topLeft.y / tileSize) - 1;
      const lastTileX = Math.floor((topLeft.x + width) / tileSize) + 1;
      const lastTileY = Math.floor((topLeft.y + height) / tileSize) + 1;
      const tileCount = 2 ** mapZoom;

      for (let ty = firstTileY; ty <= lastTileY; ty += 1) {{
        if (ty < 0 || ty >= tileCount) {{
          continue;
        }}
        for (let tx = firstTileX; tx <= lastTileX; tx += 1) {{
          const wrappedX = ((tx % tileCount) + tileCount) % tileCount;
          const tile = document.createElement("img");
          tile.className = "tile";
          tile.alt = "";
          tile.decoding = "async";
          tile.loading = "lazy";
          tile.src = tileUrl(wrappedX, ty, mapZoom);
          tile.style.left = `${{Math.round(tx * tileSize - topLeft.x)}}px`;
          tile.style.top = `${{Math.round(ty * tileSize - topLeft.y)}}px`;
          tile.onerror = () => {{
            tile.style.display = "none";
          }};
          tileLayer.appendChild(tile);
        }}
      }}
    }}

    function fitInitialView() {{
      const width = mapRoot.clientWidth || window.innerWidth;
      const height = mapRoot.clientHeight || window.innerHeight;
      for (let z = maxZoom; z >= minZoom; z -= 1) {{
        const northWest = lonLatToWorld(bounds.min_lon, bounds.max_lat, z);
        const southEast = lonLatToWorld(bounds.max_lon, bounds.min_lat, z);
        const spanX = Math.abs(southEast.x - northWest.x);
        const spanY = Math.abs(southEast.y - northWest.y);
        if (spanX <= width * 0.78 && spanY <= height * 0.78) {{
          return z;
        }}
      }}
      return minZoom;
    }}

    function initView() {{
      mapZoom = fitInitialView();
      initialZoom = mapZoom;
      initialCenter = {{ lon: centerLon, lat: centerLat }};
    }}

    function draw() {{
      svg.innerHTML = "";
      drawTiles();
      const width = mapRoot.clientWidth || window.innerWidth;
      const height = mapRoot.clientHeight || window.innerHeight;
      svg.setAttribute("viewBox", `0 0 ${{width}} ${{height}}`);

      for (const point of points) {{
        const [x, y] = project(point);
        const clusterIndex = Number(point.cluster_id || 0) - 1;
        const isContextCommune = point.assignment_status === "context_commune";
        const color = isContextCommune
          ? "#64748b"
          : point.cluster_id != null
          ? palette[Math.max(clusterIndex, 0) % palette.length]
          : "#111827";
        const isMedoid = !isContextCommune && point.insee_code === point.medoid_insee;
        const circle = document.createElementNS(ns, "circle");
        circle.setAttribute("cx", x);
        circle.setAttribute("cy", y);
        circle.setAttribute("r", isContextCommune ? 3.8 : isMedoid ? 7 : 4.5);
        circle.setAttribute("fill", color);
        circle.setAttribute("fill-opacity", isContextCommune ? 0.62 : isMedoid ? 0.96 : 0.72);
        circle.setAttribute("stroke", isMedoid ? "#111827" : "#ffffff");
        circle.setAttribute("stroke-width", isMedoid ? 2.4 : 0.8);
        circle.dataset.label = `
          <strong>${{point.name}}</strong> (${{point.insee_code}})<br>
          Type : ${{point.commune_type || ""}}<br>
          Cluster : ${{
            isContextCommune ? "commune contexte" : point.cluster_id || "non assigne"
          }}<br>
          Medoide : ${{point.medoid_name || ""}} ${{point.medoid_insee || ""}}<br>
          Temps vers medoide : ${{point.duration_to_medoid_min ?? ""}} min
        `;
        circle.addEventListener("mousemove", (event) => {{
          tooltip.innerHTML = circle.dataset.label;
          tooltip.style.left = `${{event.clientX + 12}}px`;
          tooltip.style.top = `${{event.clientY + 12}}px`;
          tooltip.style.display = "block";
        }});
        circle.addEventListener("mouseleave", () => {{
          tooltip.style.display = "none";
        }});
        svg.appendChild(circle);
      }}
    }}

    initView();
    draw();
    window.addEventListener("resize", draw);
    document.getElementById("zoomIn").addEventListener("click", () => zoomCenter(1));
    document.getElementById("zoomOut").addEventListener("click", () => zoomCenter(-1));
    document.getElementById("resetView").addEventListener("click", resetView);
    svg.addEventListener("wheel", (event) => {{
      event.preventDefault();
      zoomAt(event.deltaY < 0 ? 1 : -1, event.clientX, event.clientY);
    }}, {{ passive: false }});
    svg.addEventListener("pointerdown", (event) => {{
      if (event.target.tagName === "circle") {{
        return;
      }}
      isDragging = true;
      dragStart = {{ x: event.clientX, y: event.clientY }};
      dragCenter = {{ lon: centerLon, lat: centerLat }};
      mapRoot.classList.add("dragging");
      svg.setPointerCapture(event.pointerId);
    }});
    svg.addEventListener("pointermove", (event) => {{
      if (!isDragging) {{
        return;
      }}
      const center = lonLatToWorld(dragCenter.lon, dragCenter.lat, mapZoom);
      const nextCenter = worldToLonLat(
        center.x - (event.clientX - dragStart.x),
        center.y - (event.clientY - dragStart.y),
        mapZoom,
      );
      centerLon = nextCenter.lon;
      centerLat = nextCenter.lat;
      draw();
    }});
    svg.addEventListener("pointerup", (event) => {{
      isDragging = false;
      mapRoot.classList.remove("dragging");
      svg.releasePointerCapture(event.pointerId);
    }});

    const legend = document.getElementById("legend");
    function formatMinutes(value) {{
      return value == null ? "n/a" : `${{Number(value).toFixed(1)}} min`;
    }}
    for (const row of summary) {{
      const color = palette[(Number(row.cluster_id) - 1) % palette.length];
      const div = document.createElement("div");
      div.className = "legend-row";
      div.innerHTML = `
        <span class="swatch" style="background:${{color}}"></span>
        <span>
          <strong>${{row.cluster_id}} - ${{row.medoid_name}}</strong><br>
          <span class="muted">
            ${{row.size}} communes | max ${{formatMinutes(row.max_duration_to_medoid_min)}}
          </span>
        </span>
      `;
      legend.appendChild(div);
    }}
    const contextCount = points.filter(
      (point) => point.assignment_status === "context_commune"
    ).length;
    if (contextCount > 0) {{
      const div = document.createElement("div");
      div.className = "legend-row";
      div.innerHTML = `
        <span class="swatch" style="background:#64748b"></span>
        <span>
          <strong>Communes contexte</strong><br>
          <span class="muted">${{contextCount}} communes</span>
        </span>
      `;
      legend.appendChild(div);
    }}
  </script>
</body>
</html>
"""


def _fetch_cluster_cities(conn: sqlite3.Connection) -> list[ClusterCity]:
    rows = conn.execute(
        """
        SELECT insee_code, name, commune_type
             , lat, lon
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
        origin = row["origin_insee"]
        destination = row["destination_insee"]
        minutes = float(row["duration_sec"]) / 60.0
        _set_min_distance(distances, origin, destination, minutes)
        if symmetrize:
            _set_min_distance(distances, destination, origin, minutes)
    return distances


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


def _initial_medoids(
    codes: list[str],
    distances: dict[tuple[str, str], float],
    k: int,
    rng: random.Random,
) -> list[str]:
    shuffled = codes.copy()
    rng.shuffle(shuffled)
    coverage = {
        code: sum(1 for other in codes if isfinite(_distance(distances, other, code)))
        for code in codes
    }
    first = max(shuffled, key=lambda code: (coverage[code], code))
    medoids = [first]
    while len(medoids) < k:
        candidates = [code for code in shuffled if code not in medoids]
        next_medoid = max(
            candidates,
            key=lambda code: _nearest_finite_distance(code, medoids, distances),
        )
        medoids.append(next_medoid)
    return sorted(medoids)


def _nearest_finite_distance(
    code: str,
    medoids: list[str],
    distances: dict[tuple[str, str], float],
) -> float:
    nearest = min(_distance(distances, code, medoid) for medoid in medoids)
    return nearest if isfinite(nearest) else inf


def _assign_to_medoids(
    codes: list[str],
    medoids: list[str],
    distances: dict[tuple[str, str], float],
) -> dict[str, str | None]:
    assignments: dict[str, str | None] = {}
    for code in codes:
        nearest = min(medoids, key=lambda medoid: (_distance(distances, code, medoid), medoid))
        if isfinite(_distance(distances, code, nearest)):
            assignments[code] = nearest
        else:
            assignments[code] = None
    return assignments


def _assign_to_medoids_with_capacity(
    codes: list[str],
    medoids: list[str],
    distances: dict[tuple[str, str], float],
    *,
    max_cluster_size: int,
) -> dict[str, str | None]:
    assignments: dict[str, str | None] = {}
    remaining_capacity = {medoid: max_cluster_size for medoid in medoids}
    for medoid in medoids:
        assignments[medoid] = medoid
        remaining_capacity[medoid] -= 1

    remaining_codes = [code for code in codes if code not in medoids]
    remaining_codes.sort(
        key=lambda code: (
            _finite_medoid_count(code, medoids, distances),
            _nearest_assignment_distance(code, medoids, distances),
            code,
        )
    )
    for code in remaining_codes:
        available_medoids = [
            medoid for medoid in medoids if remaining_capacity.get(medoid, 0) > 0
        ]
        if not available_medoids:
            assignments[code] = None
            continue
        nearest = min(
            available_medoids,
            key=lambda medoid: (_distance(distances, code, medoid), medoid),
        )
        assignments[code] = nearest
        remaining_capacity[nearest] -= 1
    return assignments


def fill_clusters_with_tpc(
    pc_assignments: pd.DataFrame,
    medoids: list[str],
    tpc_cities: list[ClusterCity],
    distances: dict[tuple[str, str], float],
    *,
    max_cluster_size: int,
    fill_max_minutes: float,
) -> pd.DataFrame:
    rows = pc_assignments.to_dict(orient="records")
    cluster_ids = _cluster_ids_from_assignments(pc_assignments, medoids)
    cluster_sizes = {
        medoid: int((pc_assignments["medoid_insee"] == medoid).sum()) for medoid in medoids
    }
    candidates: list[tuple[float, str, str]] = []
    for city in tpc_cities:
        for medoid in medoids:
            duration = _distance(distances, city.insee_code, medoid)
            if isfinite(duration) and duration <= fill_max_minutes:
                candidates.append((duration, city.insee_code, medoid))
    candidates.sort()

    tpc_by_code = {city.insee_code: city for city in tpc_cities}
    assigned_tpc: set[str] = set()
    for duration, tpc_code, medoid in candidates:
        if tpc_code in assigned_tpc:
            continue
        if cluster_sizes.get(medoid, 0) >= max_cluster_size:
            continue
        city = tpc_by_code[tpc_code]
        rows.append(
            {
                "insee_code": city.insee_code,
                "name": city.name,
                "commune_type": city.commune_type,
                "lat": city.lat,
                "lon": city.lon,
                "cluster_id": cluster_ids[medoid],
                "medoid_insee": medoid,
                "medoid_name": _medoid_name(pc_assignments, medoid),
                "medoid_lat": _medoid_value(pc_assignments, medoid, "medoid_lat"),
                "medoid_lon": _medoid_value(pc_assignments, medoid, "medoid_lon"),
                "duration_to_medoid_min": round(duration, 2),
                "assignment_status": "assigned_tpc",
            }
        )
        cluster_sizes[medoid] = cluster_sizes.get(medoid, 0) + 1
        assigned_tpc.add(tpc_code)
    return pd.DataFrame(rows)


def _add_tpc_only_clusters(
    assignments: pd.DataFrame,
    medoids: list[str],
    tpc_cities: list[ClusterCity],
    distances: dict[tuple[str, str], float],
    *,
    max_extra_clusters: int,
    min_cluster_size: int,
    max_cluster_size: int,
    fill_max_minutes: float,
) -> tuple[pd.DataFrame, list[str]]:
    if max_extra_clusters <= 0:
        return assignments, medoids
    rows = assignments.to_dict(orient="records")
    assigned_codes = set(assignments["insee_code"])
    available = {
        city.insee_code: city for city in tpc_cities if city.insee_code not in assigned_codes
    }
    next_cluster_id = _next_cluster_id(assignments)
    new_medoids = medoids.copy()

    for _ in range(max_extra_clusters):
        if len(available) < min_cluster_size:
            break
        medoid = _best_tpc_medoid(available, distances, fill_max_minutes)
        if medoid is None:
            break
        members = _nearest_tpc_members(
            medoid,
            available,
            distances,
            max_cluster_size=max_cluster_size,
            fill_max_minutes=fill_max_minutes,
        )
        if len(members) < min_cluster_size:
            available.pop(medoid.insee_code, None)
            continue
        cluster_id = next_cluster_id
        next_cluster_id += 1
        new_medoids.append(medoid.insee_code)
        for duration, city in members:
            rows.append(
                _assignment_row(
                    city,
                    cluster_id=cluster_id,
                    medoid=medoid,
                    duration=duration,
                    status="assigned_tpc_cluster",
                )
            )
            available.pop(city.insee_code, None)
    return pd.DataFrame(rows), new_medoids


def _balance_small_clusters(
    assignments: pd.DataFrame,
    medoids: list[str],
    distances: dict[tuple[str, str], float],
    *,
    min_cluster_size: int,
    max_cluster_size: int,
    hard_max_size: int,
    move_max_minutes: float,
) -> tuple[pd.DataFrame, list[str]]:
    balanced = assignments.copy()
    balanced_medoids = medoids.copy()
    changed = True
    while changed:
        changed = False
        small_medoids = _small_medoids(balanced, balanced_medoids, min_cluster_size)
        if not small_medoids:
            break
        for medoid in small_medoids:
            if medoid not in balanced_medoids:
                continue
            if _try_merge_cluster(
                balanced,
                balanced_medoids,
                medoid,
                distances,
                max_cluster_size=max_cluster_size,
                move_max_minutes=move_max_minutes,
            ):
                changed = True
                continue
            if _try_dispatch_cluster(
                balanced,
                balanced_medoids,
                medoid,
                distances,
                hard_max_size=hard_max_size,
                move_max_minutes=move_max_minutes,
            ):
                changed = True
    return balanced.reset_index(drop=True), balanced_medoids


def _balanced_score(
    result: ClusterResult,
    min_cluster_size: int,
    max_cluster_size: int,
    hard_max_size: int,
) -> tuple[float, ...]:
    sizes = pd.to_numeric(result.summary["size"], errors="coerce")
    durations = pd.to_numeric(result.assignments["duration_to_medoid_min"], errors="coerce")
    small_count = int((sizes < min_cluster_size).sum())
    hard_overflow_count = int((sizes > hard_max_size).sum())
    soft_overflow_total = float((sizes - max_cluster_size).clip(lower=0).sum())
    assigned_tpc = int(
        result.assignments["assignment_status"].astype(str).str.startswith("assigned_tpc").sum()
    )
    max_duration = float(durations.max()) if not durations.dropna().empty else inf
    avg_duration = float(durations.mean()) if not durations.dropna().empty else inf
    return (
        float(small_count),
        float(hard_overflow_count),
        soft_overflow_total,
        max_duration,
        avg_duration,
        -float(assigned_tpc),
        float(len(result.medoids)),
    )


def _best_tpc_medoid(
    available: dict[str, ClusterCity],
    distances: dict[tuple[str, str], float],
    fill_max_minutes: float,
) -> ClusterCity | None:
    best: tuple[int, str] | None = None
    best_city: ClusterCity | None = None
    for city in available.values():
        coverage = sum(
            1
            for other in available.values()
            if _reachable_within(other.insee_code, city.insee_code, distances, fill_max_minutes)
        )
        candidate = (coverage, city.insee_code)
        if best is None or candidate > best:
            best = candidate
            best_city = city
    return best_city


def _nearest_tpc_members(
    medoid: ClusterCity,
    available: dict[str, ClusterCity],
    distances: dict[tuple[str, str], float],
    *,
    max_cluster_size: int,
    fill_max_minutes: float,
) -> list[tuple[float, ClusterCity]]:
    candidates: list[tuple[float, str, ClusterCity]] = []
    for city in available.values():
        duration = _distance(distances, city.insee_code, medoid.insee_code)
        if city.insee_code == medoid.insee_code:
            duration = 0.0
        if isfinite(duration) and duration <= fill_max_minutes:
            candidates.append((duration, city.insee_code, city))
    candidates.sort(key=lambda item: (item[0], item[1]))
    return [(duration, city) for duration, _, city in candidates[:max_cluster_size]]


def _small_medoids(
    assignments: pd.DataFrame,
    medoids: list[str],
    min_cluster_size: int,
) -> list[str]:
    sizes = _cluster_sizes(assignments, medoids)
    return sorted(
        [medoid for medoid, size in sizes.items() if size < min_cluster_size],
        key=lambda medoid: (sizes[medoid], medoid),
    )


def _try_merge_cluster(
    assignments: pd.DataFrame,
    medoids: list[str],
    source_medoid: str,
    distances: dict[tuple[str, str], float],
    *,
    max_cluster_size: int,
    move_max_minutes: float,
) -> bool:
    source_rows = assignments[assignments["medoid_insee"] == source_medoid]
    sizes = _cluster_sizes(assignments, medoids)
    targets = [medoid for medoid in medoids if medoid != source_medoid]
    targets.sort(key=lambda medoid: (_distance(distances, source_medoid, medoid), medoid))
    for target in targets:
        if sizes.get(source_medoid, 0) + sizes.get(target, 0) > max_cluster_size:
            continue
        if not _all_rows_reachable(source_rows, target, distances, move_max_minutes):
            continue
        _reassign_rows(assignments, source_rows.index, target, distances)
        medoids.remove(source_medoid)
        return True
    return False


def _try_dispatch_cluster(
    assignments: pd.DataFrame,
    medoids: list[str],
    source_medoid: str,
    distances: dict[tuple[str, str], float],
    *,
    hard_max_size: int,
    move_max_minutes: float,
) -> bool:
    source_rows = assignments[assignments["medoid_insee"] == source_medoid].copy()
    sizes = _cluster_sizes(assignments, medoids)
    moves: list[tuple[int, str]] = []
    local_sizes = sizes.copy()
    for row in source_rows.itertuples():
        target = _best_dispatch_target(
            row.insee_code,
            [medoid for medoid in medoids if medoid != source_medoid],
            local_sizes,
            distances,
            hard_max_size=hard_max_size,
            move_max_minutes=move_max_minutes,
        )
        if target is None:
            return False
        moves.append((row.Index, target))
        local_sizes[target] = local_sizes.get(target, 0) + 1
    for index, target in moves:
        _reassign_rows(assignments, [index], target, distances)
    medoids.remove(source_medoid)
    return True


def _best_dispatch_target(
    code: str,
    targets: list[str],
    sizes: dict[str, int],
    distances: dict[tuple[str, str], float],
    *,
    hard_max_size: int,
    move_max_minutes: float,
) -> str | None:
    candidates: list[tuple[float, str]] = []
    for target in targets:
        if sizes.get(target, 0) >= hard_max_size:
            continue
        duration = _distance(distances, code, target)
        if isfinite(duration) and duration <= move_max_minutes:
            candidates.append((duration, target))
    if not candidates:
        return None
    return min(candidates)[1]


def _cluster_ids_from_assignments(
    assignments: pd.DataFrame,
    medoids: list[str],
) -> dict[str, int]:
    cluster_ids: dict[str, int] = {}
    for medoid in medoids:
        rows = assignments[assignments["medoid_insee"] == medoid]
        if rows.empty:
            cluster_ids[medoid] = len(cluster_ids) + 1
        else:
            cluster_ids[medoid] = int(rows.iloc[0]["cluster_id"])
    return cluster_ids


def _medoid_name(assignments: pd.DataFrame, medoid: str) -> object:
    rows = assignments[assignments["insee_code"] == medoid]
    if rows.empty:
        return medoid
    return rows.iloc[0]["name"]


def _medoid_value(assignments: pd.DataFrame, medoid: str, column: str) -> object:
    rows = assignments[assignments["insee_code"] == medoid]
    if rows.empty or column not in rows.columns:
        return None
    return rows.iloc[0][column]


def _cluster_sizes(assignments: pd.DataFrame, medoids: list[str]) -> dict[str, int]:
    return {medoid: int((assignments["medoid_insee"] == medoid).sum()) for medoid in medoids}


def _all_rows_reachable(
    rows: pd.DataFrame,
    target_medoid: str,
    distances: dict[tuple[str, str], float],
    max_minutes: float,
) -> bool:
    for row in rows.itertuples():
        if not _reachable_within(row.insee_code, target_medoid, distances, max_minutes):
            return False
    return True


def _reachable_within(
    origin: str,
    destination: str,
    distances: dict[tuple[str, str], float],
    max_minutes: float,
) -> bool:
    duration = _distance(distances, origin, destination)
    return isfinite(duration) and duration <= max_minutes


def _reassign_rows(
    assignments: pd.DataFrame,
    indexes: pd.Index | list[int],
    target_medoid: str,
    distances: dict[tuple[str, str], float],
) -> None:
    target = assignments[assignments["insee_code"] == target_medoid].iloc[0]
    cluster_id = target["cluster_id"]
    for index in indexes:
        code = str(assignments.at[index, "insee_code"])
        duration = _distance(distances, code, target_medoid)
        assignments.at[index, "cluster_id"] = cluster_id
        assignments.at[index, "medoid_insee"] = target_medoid
        assignments.at[index, "medoid_name"] = target["name"]
        assignments.at[index, "medoid_lat"] = target["lat"]
        assignments.at[index, "medoid_lon"] = target["lon"]
        assignments.at[index, "duration_to_medoid_min"] = (
            round(duration, 2) if isfinite(duration) else None
        )


def _assignment_row(
    city: ClusterCity,
    *,
    cluster_id: int,
    medoid: ClusterCity,
    duration: float,
    status: str,
) -> dict[str, object]:
    return {
        "insee_code": city.insee_code,
        "name": city.name,
        "commune_type": city.commune_type,
        "lat": city.lat,
        "lon": city.lon,
        "cluster_id": cluster_id,
        "medoid_insee": medoid.insee_code,
        "medoid_name": medoid.name,
        "medoid_lat": medoid.lat,
        "medoid_lon": medoid.lon,
        "duration_to_medoid_min": round(duration, 2) if isfinite(duration) else None,
        "assignment_status": status,
    }


def _next_cluster_id(assignments: pd.DataFrame) -> int:
    cluster_ids = pd.to_numeric(assignments["cluster_id"], errors="coerce")
    if cluster_ids.dropna().empty:
        return 1
    return int(cluster_ids.max()) + 1


def _finite_medoid_count(
    code: str,
    medoids: list[str],
    distances: dict[tuple[str, str], float],
) -> int:
    return sum(1 for medoid in medoids if isfinite(_distance(distances, code, medoid)))


def _nearest_assignment_distance(
    code: str,
    medoids: list[str],
    distances: dict[tuple[str, str], float],
) -> float:
    return min((_distance(distances, code, medoid) for medoid in medoids), default=inf)


def _update_medoids(
    codes: list[str],
    assignments: dict[str, str | None],
    medoids: list[str],
    distances: dict[tuple[str, str], float],
    missing_penalty: float,
) -> list[str]:
    new_medoids: list[str] = []
    for medoid in medoids:
        members = [code for code in codes if assignments.get(code) == medoid]
        if not members:
            new_medoids.append(medoid)
            continue
        best_member = min(
            members,
            key=lambda candidate: (
                _cluster_cost(candidate, members, distances, missing_penalty),
                candidate,
            ),
        )
        new_medoids.append(best_member)
    return sorted(new_medoids)


def _cluster_cost(
    candidate: str,
    members: list[str],
    distances: dict[tuple[str, str], float],
    missing_penalty: float,
) -> float:
    total = 0.0
    for member in members:
        value = _distance(distances, member, candidate)
        total += value if isfinite(value) else missing_penalty
    return total


def _assignments_df(
    codes: list[str],
    city_by_code: dict[str, ClusterCity],
    medoids: list[str],
    assignments: dict[str, str | None],
    distances: dict[tuple[str, str], float],
) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    cluster_ids = {medoid: index + 1 for index, medoid in enumerate(medoids)}
    for code in codes:
        city = city_by_code[code]
        medoid = assignments[code]
        medoid_city = city_by_code.get(medoid) if medoid else None
        duration = _distance(distances, code, medoid) if medoid else inf
        rows.append(
            {
                "insee_code": city.insee_code,
                "name": city.name,
                "commune_type": city.commune_type,
                "lat": city.lat,
                "lon": city.lon,
                "cluster_id": cluster_ids.get(medoid),
                "medoid_insee": medoid,
                "medoid_name": medoid_city.name if medoid_city else None,
                "medoid_lat": medoid_city.lat if medoid_city else None,
                "medoid_lon": medoid_city.lon if medoid_city else None,
                "duration_to_medoid_min": round(duration, 2) if isfinite(duration) else None,
                "assignment_status": "assigned" if medoid else "unassigned",
            }
        )
    return pd.DataFrame(rows)


def _cluster_points(assignments: pd.DataFrame) -> list[dict[str, object]]:
    points: list[dict[str, object]] = []
    if assignments.empty or "lat" not in assignments.columns or "lon" not in assignments.columns:
        return points
    for row in assignments.itertuples(index=False):
        lat = getattr(row, "lat", None)
        lon = getattr(row, "lon", None)
        if pd.isna(lat) or pd.isna(lon):
            continue
        points.append(
            {
                "insee_code": row.insee_code,
                "name": row.name,
                "commune_type": row.commune_type,
                "lat": float(lat),
                "lon": float(lon),
                "cluster_id": _json_value(row.cluster_id),
                "medoid_insee": _json_value(row.medoid_insee),
                "medoid_name": _json_value(row.medoid_name),
                "duration_to_medoid_min": _json_value(row.duration_to_medoid_min),
                "assignment_status": row.assignment_status,
            }
        )
    return points


def _context_cities_df(conn: sqlite3.Connection, *, commune_type: str) -> pd.DataFrame:
    rows = conn.execute(
        """
        SELECT insee_code, name, commune_type, lat, lon
        FROM cities
        WHERE commune_type = ?
        ORDER BY name, insee_code
        """,
        (commune_type,),
    ).fetchall()
    columns = [
        "insee_code",
        "name",
        "commune_type",
        "lat",
        "lon",
        "cluster_id",
        "medoid_insee",
        "medoid_name",
        "medoid_lat",
        "medoid_lon",
        "duration_to_medoid_min",
        "assignment_status",
    ]
    if not rows:
        return pd.DataFrame(columns=columns)
    return pd.DataFrame(
        [
            {
                "insee_code": row["insee_code"],
                "name": row["name"],
                "commune_type": row["commune_type"],
                "lat": row["lat"],
                "lon": row["lon"],
                "cluster_id": None,
                "medoid_insee": None,
                "medoid_name": None,
                "medoid_lat": None,
                "medoid_lon": None,
                "duration_to_medoid_min": None,
                "assignment_status": "context_commune",
            }
            for row in rows
        ],
        columns=columns,
    )


def _fetch_cluster_cities_from_assignments(assignments: pd.DataFrame) -> list[ClusterCity]:
    cities: list[ClusterCity] = []
    for row in assignments.itertuples(index=False):
        lat = getattr(row, "lat", None)
        lon = getattr(row, "lon", None)
        cities.append(
            ClusterCity(
                insee_code=row.insee_code,
                name=row.name,
                commune_type=row.commune_type,
                lat=None if pd.isna(lat) else float(lat),
                lon=None if pd.isna(lon) else float(lon),
            )
        )
    return cities


def _assignments_with_context(assignments: pd.DataFrame, context: pd.DataFrame) -> pd.DataFrame:
    if context.empty:
        return assignments.copy()
    return pd.concat([assignments, context], ignore_index=True, sort=False)


def _threshold_label(value: float) -> str:
    if float(value).is_integer():
        return str(int(value))
    return str(value).replace(".", "p")


def _cluster_summary_rows(summary: pd.DataFrame) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for row in summary.itertuples(index=False):
        rows.append(
            {
                "cluster_id": _json_value(row.cluster_id),
                "medoid_name": _json_value(row.medoid_name),
                "size": _json_value(row.size),
                "avg_duration_to_medoid_min": _json_value(row.avg_duration_to_medoid_min),
                "max_duration_to_medoid_min": _json_value(row.max_duration_to_medoid_min),
            }
        )
    return rows


def _map_bounds(points: list[dict[str, object]]) -> dict[str, float]:
    if not points:
        return {"min_lat": 44.0, "max_lat": 46.6, "min_lon": 4.0, "max_lon": 7.3}
    latitudes = [float(point["lat"]) for point in points]
    longitudes = [float(point["lon"]) for point in points]
    lat_margin = max((max(latitudes) - min(latitudes)) * 0.04, 0.05)
    lon_margin = max((max(longitudes) - min(longitudes)) * 0.04, 0.05)
    return {
        "min_lat": min(latitudes) - lat_margin,
        "max_lat": max(latitudes) + lat_margin,
        "min_lon": min(longitudes) - lon_margin,
        "max_lon": max(longitudes) + lon_margin,
    }


def _json_value(value: object) -> object:
    if pd.isna(value):
        return None
    if isinstance(value, Integral):
        return int(value)
    if isinstance(value, Real):
        return round(float(value), 2)
    return value


def _summary_df(
    assignments: pd.DataFrame,
    medoids: list[str],
    city_by_code: dict[str, ClusterCity],
) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    for index, medoid in enumerate(medoids, start=1):
        cluster = assignments[assignments["medoid_insee"] == medoid]
        durations = pd.to_numeric(cluster["duration_to_medoid_min"], errors="coerce")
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
                "unassigned_count": int((assignments["assignment_status"] == "unassigned").sum()),
            }
        )
    return pd.DataFrame(rows)
