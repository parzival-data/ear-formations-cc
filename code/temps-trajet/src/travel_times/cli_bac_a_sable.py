"""Commandes du bac à sable (phase 1 du stage, 17 au 30 juin 2026).

Heuristiques de regroupement des communes antérieures au modèle CP-SAT :
k-medoids, regroupement PC à capacité limitée, complément TPC, variante
équilibrée et heuristique gloutonne des formations CC. Elles lisent la base
SQLite des temps de trajet produite par ``travel-times``.

Usage : ``travel-times bac-a-sable --help``. Résultats expérimentaux, à
comparer au modèle CP-SAT, pas à exploiter tels quels.
"""
from __future__ import annotations

from pathlib import Path
from typing import Annotated

import pandas as pd
import typer

from travel_times import db
from travel_times.config import load_settings
from travel_times.io_ods import write_ods
from travel_times.sandbox_cc_optimization import (
    export_cc_optimization_diagnostics,
    export_cc_optimization_result,
    run_cc_optimization_from_db,
)
from travel_times.sandbox_cc_optimization_version22juin import (
    export_cc_optimization_version22juin_result,
    run_cc_optimization_version22juin_from_db,
)
from travel_times.sandbox_clustering import (
    _fetch_duration_distances,
    _threshold_label,
    export_balanced_pc_tpc_cluster_result,
    export_cluster_result,
    export_pc_capacity_cluster_result,
    export_pc_tpc_fill_cluster_result,
    run_balanced_pc_tpc_clustering_from_db,
    run_kmedoids_from_db,
    run_pc_capacity_clustering_from_db,
    run_pc_capacity_clustering_with_tpc_fill_from_db,
)
from travel_times.sandbox_kmeans_version23juin import (
    export_kmeans_version23juin_result,
    run_kmeans_version23juin_from_db,
)
from travel_times.sandbox_repair import repair_cc_result

app = typer.Typer(help="Heuristiques experimentales de regroupement (phase 1 du stage).")


def _settings():
    return load_settings()


@app.command("cluster")
def sandbox_cluster_command(
    k: Annotated[int, typer.Option("--k", help="Nombre de clusters a construire.")],
    max_minutes: Annotated[
        float | None,
        typer.Option(
            "--max-minutes",
            help="Ignore les trajets au-dessus de ce seuil, comme s'ils etaient infinis.",
        ),
    ] = None,
    max_iter: Annotated[int, typer.Option("--max-iter")] = 30,
    seed: Annotated[int, typer.Option("--seed")] = 42,
    directed: Annotated[
        bool,
        typer.Option(
            "--directed",
            help="Utilise seulement le sens origine -> destination calcule.",
        ),
    ] = False,
    output_dir: Annotated[
        Path | None,
        typer.Option("--output-dir", file_okay=False, dir_okay=True),
    ] = None,
) -> None:
    settings = _settings()
    target_dir = output_dir or (settings.output.directory / "sandbox_clusters")
    with db.connect(settings.database.sqlite_path) as conn:
        db.init_db(conn)
        result = run_kmedoids_from_db(
            conn,
            k=k,
            max_minutes=max_minutes,
            max_iter=max_iter,
            seed=seed,
            symmetrize=not directed,
        )
        paths = export_cluster_result(result, target_dir, k=k)
    typer.echo(
        f"Clustering sandbox termine: {k} clusters, "
        f"{len(result.assignments)} communes, {result.iterations} iterations."
    )
    typer.echo("Exports generes:")
    for path in paths.values():
        typer.echo(f"- {path}")


@app.command("cluster-pc")
def sandbox_cluster_pc_command(
    max_cluster_size: Annotated[
        int,
        typer.Option(
            "--max-cluster-size",
            help="Nombre maximal de communes PC par cluster.",
        ),
    ] = 15,
    max_clusters: Annotated[
        int,
        typer.Option(
            "--max-clusters",
            help="Nombre maximal de clusters PC autorises.",
        ),
    ] = 50,
    k: Annotated[
        int | None,
        typer.Option(
            "--k",
            help="Nombre de clusters. Par defaut: autant que possible, sans depasser max-clusters.",
        ),
    ] = None,
    max_minutes: Annotated[
        float | None,
        typer.Option(
            "--max-minutes",
            help="Ignore les trajets au-dessus de ce seuil, comme s'ils etaient infinis.",
        ),
    ] = None,
    max_iter: Annotated[int, typer.Option("--max-iter")] = 30,
    seed: Annotated[int, typer.Option("--seed")] = 42,
    directed: Annotated[
        bool,
        typer.Option(
            "--directed",
            help="Utilise seulement le sens origine -> destination calcule.",
        ),
    ] = False,
    output_dir: Annotated[
        Path | None,
        typer.Option("--output-dir", file_okay=False, dir_okay=True),
    ] = None,
) -> None:
    settings = _settings()
    target_dir = output_dir or (settings.output.directory / "sandbox_pc_clusters")
    with db.connect(settings.database.sqlite_path) as conn:
        db.init_db(conn)
        try:
            result = run_pc_capacity_clustering_from_db(
                conn,
                max_cluster_size=max_cluster_size,
                max_clusters=max_clusters,
                k=k,
                max_minutes=max_minutes,
                max_iter=max_iter,
                seed=seed,
                symmetrize=not directed,
            )
        except ValueError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(1) from exc
        paths = export_pc_capacity_cluster_result(
            conn,
            result,
            target_dir,
            max_cluster_size=max_cluster_size,
        )
    typer.echo(
        f"Clustering PC sandbox termine: {len(result.medoids)} clusters, "
        f"{len(result.assignments)} communes PC, maximum {max_cluster_size} par cluster."
    )
    typer.echo("Les communes contexte sont affichees sur la carte, sans entrer dans le calcul.")
    typer.echo("Exports generes:")
    for path in paths.values():
        typer.echo(f"- {path}")


@app.command("cluster-pc-fill")
def sandbox_cluster_pc_fill_command(
    fill_max_minutes: Annotated[
        float,
        typer.Option(
            "--fill-max-minutes",
            help="Temps maximal TPC -> medoide pour remplir un cluster.",
        ),
    ],
    max_cluster_size: Annotated[
        int,
        typer.Option(
            "--max-cluster-size",
            help="Nombre maximal de communes PC/TPC par cluster.",
        ),
    ] = 15,
    max_clusters: Annotated[
        int,
        typer.Option(
            "--max-clusters",
            help="Nombre maximal de clusters PC autorises.",
        ),
    ] = 50,
    k: Annotated[
        int | None,
        typer.Option(
            "--k",
            help="Nombre de clusters. Par defaut: autant que possible, sans depasser max-clusters.",
        ),
    ] = None,
    max_minutes: Annotated[
        float | None,
        typer.Option(
            "--max-minutes",
            help="Ignore les trajets PC au-dessus de ce seuil pendant le clustering.",
        ),
    ] = None,
    max_iter: Annotated[int, typer.Option("--max-iter")] = 30,
    seed: Annotated[int, typer.Option("--seed")] = 42,
    directed: Annotated[
        bool,
        typer.Option(
            "--directed",
            help="Utilise seulement le sens origine -> destination calcule.",
        ),
    ] = False,
    output_dir: Annotated[
        Path | None,
        typer.Option("--output-dir", file_okay=False, dir_okay=True),
    ] = None,
) -> None:
    settings = _settings()
    target_dir = output_dir or (settings.output.directory / "sandbox_pc_tpc_fill")
    with db.connect(settings.database.sqlite_path) as conn:
        db.init_db(conn)
        try:
            result = run_pc_capacity_clustering_with_tpc_fill_from_db(
                conn,
                max_cluster_size=max_cluster_size,
                max_clusters=max_clusters,
                k=k,
                fill_max_minutes=fill_max_minutes,
                max_minutes=max_minutes,
                max_iter=max_iter,
                seed=seed,
                symmetrize=not directed,
            )
        except ValueError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(1) from exc
        paths = export_pc_tpc_fill_cluster_result(
            result,
            target_dir,
            max_cluster_size=max_cluster_size,
            fill_max_minutes=fill_max_minutes,
        )
    tpc_count = int((result.assignments["assignment_status"] == "assigned_tpc").sum())
    typer.echo(
        f"Clustering PC+TPC sandbox termine: {len(result.medoids)} clusters, "
        f"{len(result.assignments)} communes retenues, dont {tpc_count} TPC ajoutees."
    )
    typer.echo("Toutes les TPC ne sont pas forcees: seules celles sous le seuil sont ajoutees.")
    typer.echo("Exports generes:")
    for path in paths.values():
        typer.echo(f"- {path}")


@app.command("cluster-pc-fill-balanced")
def sandbox_cluster_pc_fill_balanced_command(
    fill_max_minutes: Annotated[
        float,
        typer.Option(
            "--fill-max-minutes",
            help="Temps maximal TPC -> medoide pour remplir ou creer un cluster.",
        ),
    ] = 60.0,
    max_cluster_size: Annotated[
        int,
        typer.Option(
            "--max-cluster-size",
            help="Taille cible maximale PC/TPC par cluster.",
        ),
    ] = 12,
    min_cluster_size: Annotated[
        int,
        typer.Option(
            "--min-cluster-size",
            help="Taille minimale souhaitee PC/TPC par cluster.",
        ),
    ] = 5,
    overflow_allowance: Annotated[
        int,
        typer.Option(
            "--overflow-allowance",
            help="Depassement autorise en dernier recours au-dessus de max-cluster-size.",
        ),
    ] = 3,
    max_clusters: Annotated[
        int,
        typer.Option(
            "--max-clusters",
            help="Nombre maximal de clusters construits avec les PC.",
        ),
    ] = 50,
    extra_tpc_clusters: Annotated[
        int,
        typer.Option(
            "--extra-tpc-clusters",
            help="Nombre maximal de clusters supplementaires composes de TPC.",
        ),
    ] = 5,
    k: Annotated[
        int | None,
        typer.Option(
            "--k",
            help="Nombre de clusters PC a tester. Par defaut, plusieurs k sont essayes.",
        ),
    ] = None,
    max_minutes: Annotated[
        float | None,
        typer.Option(
            "--max-minutes",
            help="Ignore les trajets PC au-dessus de ce seuil pendant le clustering.",
        ),
    ] = None,
    max_iter: Annotated[int, typer.Option("--max-iter")] = 30,
    seed: Annotated[int, typer.Option("--seed")] = 42,
    directed: Annotated[
        bool,
        typer.Option(
            "--directed",
            help="Utilise seulement le sens origine -> destination calcule.",
        ),
    ] = False,
    output_dir: Annotated[
        Path | None,
        typer.Option("--output-dir", file_okay=False, dir_okay=True),
    ] = None,
) -> None:
    settings = _settings()
    target_dir = output_dir or (settings.output.directory / "sandbox_pc_tpc_balanced")
    with db.connect(settings.database.sqlite_path) as conn:
        db.init_db(conn)
        try:
            result = run_balanced_pc_tpc_clustering_from_db(
                conn,
                max_cluster_size=max_cluster_size,
                min_cluster_size=min_cluster_size,
                overflow_allowance=overflow_allowance,
                max_clusters=max_clusters,
                extra_tpc_clusters=extra_tpc_clusters,
                k=k,
                fill_max_minutes=fill_max_minutes,
                max_minutes=max_minutes,
                max_iter=max_iter,
                seed=seed,
                symmetrize=not directed,
            )
        except ValueError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(1) from exc
        paths = export_balanced_pc_tpc_cluster_result(
            result,
            target_dir,
            max_cluster_size=max_cluster_size,
            min_cluster_size=min_cluster_size,
            fill_max_minutes=fill_max_minutes,
        )
    sizes = result.summary["size"]
    typer.echo(
        f"Clustering equilibre termine: {len(result.medoids)} clusters, "
        f"taille min={int(sizes.min())}, taille max={int(sizes.max())}."
    )
    typer.echo("Exports generes:")
    for path in paths.values():
        typer.echo(f"- {path}")


@app.command("cluster-version23juin")
def sandbox_cluster_version23juin_command(
    k: Annotated[
        int,
        typer.Option("--k", help="Nombre de clusters k-means a construire."),
    ] = 40,
    matrix_path: Annotated[
        Path | None,
        typer.Option(
            "--matrix-path",
            file_okay=True,
            dir_okay=False,
            help=(
                "Matrice ODS des temps en minutes. Par defaut, les temps sont lus "
                "directement depuis SQLite."
            ),
        ),
    ] = None,
    max_minutes: Annotated[
        float | None,
        typer.Option(
            "--max-minutes",
            help="Traite les trajets au-dessus de ce seuil comme manquants.",
        ),
    ] = None,
    max_iter: Annotated[int, typer.Option("--max-iter")] = 50,
    seed: Annotated[int, typer.Option("--seed")] = 42,
    missing_penalty_multiplier: Annotated[
        float,
        typer.Option(
            "--missing-penalty-multiplier",
            help="Multiplicateur applique au plus grand temps connu pour remplacer les manquants.",
        ),
    ] = 10.0,
    directed: Annotated[
        bool,
        typer.Option(
            "--directed/--symmetrize",
            help="Par defaut, conserve le sens origine -> destination.",
        ),
    ] = True,
    output_dir: Annotated[
        Path | None,
        typer.Option("--output-dir", file_okay=False, dir_okay=True),
    ] = None,
) -> None:
    settings = _settings()
    target_dir = output_dir or (settings.output.directory / "sandbox_clusters" / "version23juin")
    with db.connect(settings.database.sqlite_path) as conn:
        db.init_db(conn)
        try:
            result = run_kmeans_version23juin_from_db(
                conn,
                k=k,
                matrix_path=matrix_path,
                max_minutes=max_minutes,
                max_iter=max_iter,
                seed=seed,
                symmetrize=not directed,
                missing_penalty_multiplier=missing_penalty_multiplier,
            )
        except ValueError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(1) from exc
        paths = export_kmeans_version23juin_result(result, target_dir, k=k)
    sizes = result.cluster_result.summary["size"]
    typer.echo(
        "Clustering Version23juin termine: "
        f"{k} clusters, {len(result.cluster_result.assignments)} communes, "
        f"taille min={int(sizes.min())}, taille max={int(sizes.max())}, "
        f"{result.cluster_result.iterations} iterations."
    )
    typer.echo(
        "Note: les trajets manquants sont remplaces par une penalite finie "
        f"de {result.missing_penalty:.2f} min pour permettre le k-means."
    )
    typer.echo("Exports generes:")
    for path in paths.values():
        typer.echo(f"- {path}")


@app.command("optimize-cc")
def sandbox_optimize_cc_command(
    mvf: Annotated[
        int,
        typer.Option(
            "--mvf",
            help="Nombre maximal de coordinateurs communaux par formation.",
        ),
    ] = 12,
    ttm: Annotated[
        float,
        typer.Option(
            "--ttm",
            help="Temps de trajet maximal autorise vers une formation, en minutes.",
        ),
    ] = 60.0,
    min_cc: Annotated[
        int,
        typer.Option(
            "--min-cc",
            help="Remplissage minimal souhaite, en coordinateurs communaux.",
        ),
    ] = 5,
    max_pc_formations: Annotated[
        int,
        typer.Option(
            "--max-pc-formations",
            help="Nombre maximal de formations ouvertes dans des communes PC.",
        ),
    ] = 50,
    max_tpc_formations: Annotated[
        int,
        typer.Option(
            "--max-tpc-formations",
            help="Nombre maximal de formations supplementaires ouvertes dans des TPC.",
        ),
    ] = 5,
    k: Annotated[
        int | None,
        typer.Option(
            "--k",
            help="Nombre de pivots PC a tester. Par defaut, plusieurs valeurs sont essayees.",
        ),
    ] = None,
    population_input: Annotated[
        Path | None,
        typer.Option(
            "--population-input",
            file_okay=True,
            dir_okay=False,
            help="ODS contenant la population. Par defaut: ../../donnees/brutes/info_minimum.ods.",
        ),
    ] = Path("../../donnees/brutes/info_minimum.ods"),
    population_sheet: Annotated[
        str | None,
        typer.Option(
            "--population-sheet",
            help="Feuille ODS a lire pour la population. Par defaut: premiere feuille.",
        ),
    ] = None,
    max_iter: Annotated[int, typer.Option("--max-iter")] = 30,
    seed: Annotated[int, typer.Option("--seed")] = 42,
    directed: Annotated[
        bool,
        typer.Option(
            "--directed",
            help="Utilise seulement le sens origine -> destination calcule.",
        ),
    ] = False,
    output_dir: Annotated[
        Path | None,
        typer.Option("--output-dir", file_okay=False, dir_okay=True),
    ] = None,
) -> None:
    settings = _settings()
    target_dir = output_dir or (settings.output.directory / "sandbox_cc_optimization")
    with db.connect(settings.database.sqlite_path) as conn:
        db.init_db(conn)
        try:
            result = run_cc_optimization_from_db(
                conn,
                population_path=population_input,
                population_sheet_name=population_sheet,
                mvf=mvf,
                ttm=ttm,
                min_cc=min_cc,
                max_pc_formations=max_pc_formations,
                max_tpc_formations=max_tpc_formations,
                k=k,
                max_iter=max_iter,
                seed=seed,
                symmetrize=not directed,
            )
        except ValueError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(1) from exc
        paths = export_cc_optimization_result(
            result,
            target_dir,
            mvf=mvf,
            ttm=ttm,
            min_cc=min_cc,
            max_pc_formations=max_pc_formations,
            max_tpc_formations=max_tpc_formations,
        )
    pc_formations = int((result.summary["formation_source"] == "PC").sum())
    tpc_formations = int((result.summary["formation_source"] == "TPC").sum())
    unassigned_count = len(result.unassigned)
    typer.echo(
        "Optimisation CC sandbox terminee: "
        f"{len(result.summary)} formations ({pc_formations} PC, {tpc_formations} TPC), "
        f"{len(result.assignments)} communes affectees, {unassigned_count} non affectees."
    )
    typer.echo(
        f"Parametres: mvf={mvf} CC, min={min_cc} CC, ttm={ttm:g} min, "
        f"k teste={result.tested_k}."
    )
    typer.echo("Exports generes:")
    for path in paths.values():
        typer.echo(f"- {path}")


@app.command("optimize-cc-version22juin")
def sandbox_optimize_cc_version22juin_command(
    mvf: Annotated[
        int,
        typer.Option(
            "--mvf",
            help="Nombre maximal de coordinateurs communaux par formation.",
        ),
    ] = 12,
    ttm: Annotated[
        float,
        typer.Option(
            "--ttm",
            help="Temps de trajet maximal autorise vers une formation, en minutes.",
        ),
    ] = 60.0,
    min_cc: Annotated[
        int,
        typer.Option(
            "--min-cc",
            help="Remplissage minimal obligatoire des groupes PC, en CC.",
        ),
    ] = 6,
    min_pivot_population: Annotated[
        int,
        typer.Option(
            "--min-pivot-population",
            help="Population strictement minimale pour autoriser une commune PC comme pivot.",
        ),
    ] = 1500,
    max_pc_formations: Annotated[
        int,
        typer.Option(
            "--max-pc-formations",
            help="Nombre maximal de formations ouvertes dans des communes PC.",
        ),
    ] = 50,
    k: Annotated[
        int | None,
        typer.Option(
            "--k",
            help="Nombre de pivots PC a tester. Par defaut, plusieurs valeurs sont essayees.",
        ),
    ] = None,
    population_input: Annotated[
        Path | None,
        typer.Option(
            "--population-input",
            file_okay=True,
            dir_okay=False,
            help="ODS contenant la population. Par defaut: ../../donnees/brutes/info_minimum.ods.",
        ),
    ] = Path("../../donnees/brutes/info_minimum.ods"),
    population_sheet: Annotated[
        str | None,
        typer.Option(
            "--population-sheet",
            help="Feuille ODS a lire pour la population. Par defaut: premiere feuille.",
        ),
    ] = None,
    max_iter: Annotated[int, typer.Option("--max-iter")] = 30,
    seed: Annotated[int, typer.Option("--seed")] = 42,
    directed: Annotated[
        bool,
        typer.Option(
            "--directed/--symmetrize",
            help="Par defaut, utilise seulement le sens origine -> destination calcule.",
        ),
    ] = True,
    output_dir: Annotated[
        Path | None,
        typer.Option("--output-dir", file_okay=False, dir_okay=True),
    ] = None,
) -> None:
    settings = _settings()
    target_dir = output_dir or (
        settings.output.directory / "sandbox_cc_optimization" / "version22juin"
    )
    with db.connect(settings.database.sqlite_path) as conn:
        db.init_db(conn)
        try:
            result = run_cc_optimization_version22juin_from_db(
                conn,
                population_path=population_input,
                population_sheet_name=population_sheet,
                mvf=mvf,
                ttm=ttm,
                min_cc=min_cc,
                min_pivot_population=min_pivot_population,
                max_pc_formations=max_pc_formations,
                k=k,
                max_iter=max_iter,
                seed=seed,
                symmetrize=not directed,
            )
        except ValueError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(1) from exc
        paths = export_cc_optimization_version22juin_result(
            result,
            target_dir,
            mvf=mvf,
            ttm=ttm,
            min_cc=min_cc,
            min_pivot_population=min_pivot_population,
            max_pc_formations=max_pc_formations,
        )
    unassigned_pc = int((result.unassigned["commune_type"] == "PC").sum())
    unassigned_tpc = int((result.unassigned["commune_type"] == "TPC").sum())
    pc_formations = int((result.summary["formation_source"] == "PC_VERSION22JUIN").sum())
    tpc_formations = int((result.summary["formation_source"] == "TPC_VERSION22JUIN").sum())
    assigned_pc = int((result.assignments["commune_type"] == "PC").sum())
    assigned_tpc = int((result.assignments["commune_type"] == "TPC").sum())
    typer.echo(
        "Optimisation CC Version22juin terminee: "
        f"{len(result.summary)} formations ({pc_formations} PC, {tpc_formations} TPC), "
        f"{assigned_pc} PC affectees, {assigned_tpc} TPC affectees, "
        f"{unassigned_pc} PC non affectees, {unassigned_tpc} TPC non affectees."
    )
    typer.echo(
        f"Parametres: mvf={mvf} CC, min={min_cc} CC, ttm={ttm:g} min, "
        f"pivots population > {min_pivot_population}, k teste={result.tested_k}."
    )
    typer.echo("Exports generes:")
    for path in paths.values():
        typer.echo(f"- {path}")


@app.command("repair-cc")
def sandbox_repair_cc_command(
    mvf: Annotated[int, typer.Option("--mvf", help="Capacite du scenario a reparer, en CC.")] = 14,
    ttm: Annotated[float, typer.Option("--ttm", help="Temps maximal, en minutes.")] = 60.0,
    min_cc: Annotated[int, typer.Option("--min-cc", help="Remplissage minimal, en CC.")] = 5,
    max_pc_formations: Annotated[
        int, typer.Option("--max-pc-formations", help="Budget de formations PC (etape 3).")
    ] = 50,
    max_tpc_formations: Annotated[
        int, typer.Option("--max-tpc-formations", help="Budget de formations TPC (etape 3).")
    ] = 5,
    input_dir: Annotated[
        Path | None,
        typer.Option(
            "--input-dir",
            file_okay=False,
            help="Dossier des sorties de optimize-cc. Par defaut: sandbox_cc_optimization.",
        ),
    ] = None,
    output_dir: Annotated[Path | None, typer.Option("--output-dir", file_okay=False)] = None,
    directed: Annotated[bool, typer.Option("--directed")] = False,
) -> None:
    """Reparation locale stricte d'un resultat optimize-cc (insertion, echange)."""
    settings = _settings()
    source_dir = input_dir or (settings.output.directory / "sandbox_cc_optimization")
    prefix = f"cc_optimization_ttm{_threshold_label(ttm)}min_mvf{mvf}_mincc{min_cc}"
    try:
        frames = {
            name: pd.read_csv(source_dir / f"{prefix}_{name}.csv", dtype=str)
            for name in ("assignments", "unassigned", "summary")
        }
    except FileNotFoundError as exc:
        typer.echo(f"{exc}. Lancer d'abord optimize-cc avec les memes parametres.", err=True)
        raise typer.Exit(1) from exc
    with db.connect(settings.database.sqlite_path) as conn:
        distances = _fetch_duration_distances(conn, max_minutes=None, symmetrize=not directed)
    result = repair_cc_result(
        frames["assignments"], frames["unassigned"], frames["summary"], distances,
        mvf=mvf, ttm=ttm, min_cc=min_cc,
        max_pc_formations=max_pc_formations, max_tpc_formations=max_tpc_formations,
    )
    target_dir = output_dir or (source_dir.parent / "sandbox_cc_repair")
    target_dir.mkdir(parents=True, exist_ok=True)
    out_prefix = f"repair_ttm{_threshold_label(ttm)}min_mvf{mvf}_mincc{min_cc}"
    tables = {
        "assignments": result.assignments,
        "summary": result.summary,
        "unassigned": result.unassigned,
        "actions": result.actions,
    }
    for name, frame in tables.items():
        frame.to_csv(target_dir / f"{out_prefix}_{name}.csv", index=False)
    write_ods(target_dir / f"{out_prefix}.ods", tables)
    typer.echo(
        f"Reparation terminee: {len(result.actions)} mouvements, "
        f"{len(result.unassigned)} encore non affectees, {len(result.summary)} formations."
    )
    typer.echo(f"Exports: {target_dir}")


@app.command("optimize-cc-diagnostics")
def sandbox_optimize_cc_diagnostics_command(
    mvf: Annotated[
        int,
        typer.Option(
            "--mvf",
            help="Scenario a diagnostiquer: nombre maximal de CC par formation.",
        ),
    ] = 12,
    ttm: Annotated[
        float,
        typer.Option(
            "--ttm",
            help="Temps maximal du scenario, en minutes.",
        ),
    ] = 60.0,
    min_cc: Annotated[
        int,
        typer.Option(
            "--min-cc",
            help="Remplissage minimal du scenario, en CC.",
        ),
    ] = 5,
    compare_mvf: Annotated[
        int | None,
        typer.Option(
            "--compare-mvf",
            help="Autre scenario mvf a comparer au scenario principal.",
        ),
    ] = None,
    top_options: Annotated[
        int,
        typer.Option(
            "--top-options",
            help="Nombre d'options de formation a conserver par commune non affectee.",
        ),
    ] = 10,
    sparse_path: Annotated[
        Path | None,
        typer.Option(
            "--sparse-path",
            file_okay=True,
            dir_okay=False,
            help="CSV sparse des temps routiers. Par defaut: data/output/travel_times_sparse.csv.",
        ),
    ] = None,
    output_dir: Annotated[
        Path | None,
        typer.Option(
            "--output-dir",
            file_okay=False,
            dir_okay=True,
            help="Dossier contenant les exports sandbox CC.",
        ),
    ] = None,
) -> None:
    settings = _settings()
    target_dir = output_dir or (settings.output.directory / "sandbox_cc_optimization")
    sparse = sparse_path or (settings.output.directory / "travel_times_sparse.csv")
    try:
        paths = export_cc_optimization_diagnostics(
            target_dir,
            mvf=mvf,
            ttm=ttm,
            min_cc=min_cc,
            sparse_path=sparse,
            compare_mvf=compare_mvf,
            top_options=top_options,
        )
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    typer.echo("Diagnostics optimisation CC generes:")
    for path in paths.values():
        typer.echo(f"- {path}")

