"""Interface en ligne de commande du projet."""

from __future__ import annotations

import argparse
import dataclasses
import json
from pathlib import Path

from cc_formation_optimizer.config import ConfigError, load_config
from cc_formation_optimizer.data_preparation import DataPreparationError, prepare_data
from cc_formation_optimizer.data_loading import DataLoadingError, load_communes, load_compatibilities, load_travel_times
from cc_formation_optimizer.evaluation import (
    EvaluationError,
    _match_codes,
    evaluate_solution,
    read_assignments,
    write_comparison,
    write_evaluation,
)
from cc_formation_optimizer.diagnostics import run_pre_solve_diagnostics
from cc_formation_optimizer.export import ExportError, export_solution
from cc_formation_optimizer.heuristique_transport.reaffectation import (
    ErreurReaffectation,
    ecrire_reaffectation,
    modifier_sessions,
    reaffecter,
    sessions_depuis_solution,
)
from cc_formation_optimizer.guided_run import (
    GuidedRunError,
    GuidedRunOptions,
    ensure_travel_time_diagonal,
    run_guided,
)
from cc_formation_optimizer.map_export import MapExportError, export_solution_map, render_map_from_exports
from cc_formation_optimizer.menu import PROFILS, ecrire_menu, resoudre_menu
from cc_formation_optimizer.model_builder import build_model
from cc_formation_optimizer.poids import (
    ErreurPoids,
    ecrire_poids,
    lire_evaluation,
    lire_menu,
    lire_preferences,
    poids_compatibles,
    preferences_inverses,
    resultat_en_dict,
)
from cc_formation_optimizer.parameters import build_derived_parameters
from cc_formation_optimizer.business_postprocess import PostprocessError, postprocess_business_rules
from cc_formation_optimizer.relaxation import export_relaxation_reports, run_relaxation_workflow
from cc_formation_optimizer.solution_extractor import SolutionExtractionError, extract_solution
from cc_formation_optimizer.solver import solve_model
from cc_formation_optimizer.validation import SolutionValidationError, validate_solution


def build_parser() -> argparse.ArgumentParser:
    """Construit le parseur CLI de l'optimiseur.

    Returns
    -------
    argparse.ArgumentParser
        Parseur contenant les commandes de validation, preparation,
        diagnostic, resolution, export, carte, relaxation et post-traitement.
    """

    parser = argparse.ArgumentParser(prog="cc-formation-optimizer")
    subparsers = parser.add_subparsers(dest="command", required=True)

    validate = subparsers.add_parser("validate-config", help="Valide un fichier de configuration YAML.")
    validate.add_argument("--config", type=Path, default=Path("config/config_ear2027.yaml"))

    show = subparsers.add_parser("show-config", help="Affiche un resume de la configuration.")
    show.add_argument("--config", type=Path, default=Path("config/config_ear2027.yaml"))

    prepare = subparsers.add_parser("prepare-data", help="Prepare les donnees brutes reelles en CSV propres.")
    prepare.add_argument("--config", type=Path, default=Path("config/config_ear2027.yaml"))
    prepare.add_argument("--input-dir", type=Path, default=None, help="Dossier des donnees brutes.")
    prepare.add_argument("--output-dir", type=Path, default=None, help="Dossier des CSV propres.")
    prepare.add_argument("--report", action="store_true", help="Produit le rapport Markdown et les statistiques JSON.")
    prepare.add_argument("--dry-run", action="store_true", help="Analyse sans ecrire de fichiers.")
    prepare.add_argument("--strict", action="store_true", help="Echoue en presence d'anomalies bloquantes.")
    prepare.add_argument(
        "--sans-diagonales",
        dest="diagonales",
        action="store_false",
        help=(
            "N'ajoute pas les trajets commune -> elle-meme (0 min). Par defaut ils sont "
            "ajoutes (D-029), sinon aucun pivot ne peut etre dans sa propre session."
        ),
    )
    prepare.add_argument(
        "--diagonales",
        dest="diagonales",
        action="store_true",
        help="Comportement par defaut, garde pour compatibilite.",
    )
    prepare.set_defaults(diagonales=True)

    guided = subparsers.add_parser(
        "guided-run",
        help="Guide pas a pas un utilisateur non expert dans tout le pipeline.",
    )
    guided.add_argument("--config", type=Path, default=Path("config/config_ear2027.yaml"))
    guided.add_argument("--yes", action="store_true", help="Confirme automatiquement les etapes non longues.")
    guided.add_argument("--skip-travel-times", action="store_true", help="Ignore l'etape travel_time_core.")
    guided.add_argument("--skip-solve", action="store_true", help="Ne lance pas le solveur.")
    guided.add_argument("--skip-map", action="store_true", help="Ne regenere pas la carte seule.")
    guided.add_argument("--skip-postprocess", action="store_true", help="Ignore la surcouche metier.")
    guided.add_argument("--input-dir", type=Path, default=None, help="Dossier des fichiers bruts.")
    guided.add_argument("--processed-dir", type=Path, default=None, help="Dossier des CSV propres.")
    guided.add_argument("--output-dir", type=Path, default=None, help="Dossier racine des exports.")

    diagnose = subparsers.add_parser("diagnose", help="Lance le diagnostic pre-resolution sans resoudre.")
    diagnose.add_argument("--config", type=Path, default=Path("config/config_ear2027.yaml"))

    solve = subparsers.add_parser("solve", help="Construit et resout le modele CP-SAT minimal.")
    solve.add_argument("--config", type=Path, default=Path("config/config_ear2027.yaml"))
    solve.add_argument("--export", action="store_true", help="Produit les exports finaux apres validation.")
    solve.add_argument("--map", action="store_true", help="Produit la carte HTML autonome apres validation.")
    solve.add_argument("--output-dir", type=Path, default=None, help="Repertoire racine des exports.")

    solve_relaxed = subparsers.add_parser("solve-relaxed", help="Resout avec assouplissement hierarchique.")
    solve_relaxed.add_argument("--config", type=Path, default=Path("config/config_ear2027.yaml"))
    solve_relaxed.add_argument("--export", action="store_true", help="Produit les exports de la solution retenue.")
    solve_relaxed.add_argument("--map", action="store_true", help="Produit la carte HTML autonome avec --export.")
    solve_relaxed.add_argument("--output-dir", type=Path, default=None, help="Repertoire racine des exports.")

    render_map = subparsers.add_parser("render-map", help="Regenere la carte depuis des exports existants, sans solveur.")
    render_map.add_argument("--config", type=Path, default=Path("config/config_ear2027.yaml"))
    render_map.add_argument("--solution-dir", type=Path, default=None, help="Racine contenant solutions/ et reports/.")
    render_map.add_argument("--sessions", type=Path, default=None, help="CSV sessions existant.")
    render_map.add_argument("--assignments", type=Path, default=None, help="CSV communes affectees existant.")
    render_map.add_argument("--stats", type=Path, default=None, help="JSON statistiques solution existant.")
    render_map.add_argument("--output", type=Path, default=None, help="Fichier HTML de sortie.")

    postprocess = subparsers.add_parser(
        "postprocess-business-rules",
        help="Analyse les exports existants et produit des propositions metier post-optimisation.",
    )
    postprocess.add_argument("--config", type=Path, default=Path("config/config_ear2027.yaml"))
    postprocess.add_argument("--input-dir", type=Path, default=Path("outputs"), help="Racine contenant solutions/.")
    postprocess.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Dossier des CSV de propositions. Par defaut: <input-dir>/postprocess.",
    )
    postprocess.add_argument(
        "--min-travel-time-gain-min",
        type=int,
        default=5,
        help="Gain minimal en minutes pour proposer un rattachement a un autre pivot de meme type.",
    )

    evaluate = subparsers.add_parser(
        "evaluate",
        help="Mesure une ou plusieurs solutions (CP-SAT, heuristiques, manuelle) avec les regles du modele.",
    )
    evaluate.add_argument("--config", type=Path, default=Path("config/config_ear2027.yaml"))
    evaluate.add_argument(
        "--solution",
        action="append",
        required=True,
        metavar="NOM=FICHIER.csv",
        help="Solution a evaluer (repetable). Exemple : --solution cp-sat=outputs/solutions/communes_affectees.csv",
    )
    evaluate.add_argument("--output-dir", type=Path, default=Path("outputs/evaluation"))
    evaluate.add_argument(
        "--min-cc",
        type=int,
        default=None,
        help="Remplace L (remplissage minimal) pour juger une solution, ex. 5 pour celles de juin 2026.",
    )

    reassign = subparsers.add_parser(
        "reassign",
        help="Garde les sessions d'une solution et reaffecte toutes les communes a l'optimum (flot de cout minimal).",
    )
    reassign.add_argument("--config", type=Path, default=Path("config/config_ear2027.yaml"))
    reassign.add_argument(
        "--solution",
        type=Path,
        required=True,
        help="Solution de depart (CSV CP-SAT ou heuristique) dont on garde les sessions (pivot, type).",
    )
    reassign.add_argument(
        "--fermer", action="append", default=[], metavar="ID_SESSION", help="Session a fermer (repetable)."
    )
    reassign.add_argument(
        "--ouvrir",
        action="append",
        default=[],
        metavar="PIVOT[:TYPE]",
        help="Session a ouvrir sur ce pivot, type PC par defaut (repetable). Exemple : --ouvrir 69123:PC",
    )
    reassign.add_argument("--output-dir", type=Path, default=Path("outputs/reaffectation"))

    menu = subparsers.add_parser(
        "menu",
        help="Produit 3 ou 4 solutions contrastees (reference, moins de sessions, trajet, pire trajet).",
    )
    menu.add_argument("--config", type=Path, default=Path("config/config_ear2027.yaml"))
    menu.add_argument(
        "--profil",
        action="append",
        choices=sorted(PROFILS),
        default=None,
        help="Profil a resoudre (repetable). Par defaut : tous.",
    )
    menu.add_argument(
        "--temps-par-etape", type=float, default=300.0, help="Limite de chaque resolution CP-SAT, en secondes."
    )
    menu.add_argument(
        "--tolerance",
        type=float,
        default=0.0,
        help="Marge (en %%) laissee sur le critere prioritaire a l'etape 2. 0 : ordre strict.",
    )
    menu.add_argument("--export", action="store_true", help="Exporte chaque solution (CSV, rapport) par profil.")
    menu.add_argument("--map", action="store_true", help="Ajoute la carte HTML de chaque solution.")
    menu.add_argument("--output-dir", type=Path, default=Path("outputs/menu"))

    poids = subparsers.add_parser(
        "poids",
        help="Cherche des poids compatibles avec des preferences (comparaisons ou solution retenue).",
    )
    poids.add_argument("--config", type=Path, default=Path("config/config_ear2027.yaml"))
    poids.add_argument("--menu", type=Path, default=None, help="menu.csv produit par la commande menu.")
    poids.add_argument(
        "--evaluation",
        type=Path,
        action="append",
        default=[],
        help="evaluation_*.json produit par evaluate (repetable), ex. la solution manuelle de juin.",
    )
    poids.add_argument("--preferences", type=Path, default=None, help="CSV gagnant,perdant (une comparaison par ligne).")
    poids.add_argument(
        "--inverse",
        default=None,
        metavar="SOLUTION",
        help="Optimisation inverse : cette solution est preferee a toutes les autres.",
    )
    poids.add_argument("--output-dir", type=Path, default=Path("outputs/poids"))

    return parser


def main(argv: list[str] | None = None) -> int:
    """Point d'entree CLI.

    Parameters
    ----------
    argv : list[str] | None, default=None
        Arguments a parser. ``None`` signifie que ``argparse`` lit les
        arguments du processus courant.

    Returns
    -------
    int
        Code de sortie de la commande.

    Raises
    ------
    SystemExit
        Via ``argparse`` pour les erreurs d'usage ou de donnees signalees a
        l'utilisateur.
    """

    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "guided-run":
        try:
            return run_guided(
                GuidedRunOptions(
                    config_path=args.config,
                    yes=args.yes,
                    skip_travel_times=args.skip_travel_times,
                    skip_solve=args.skip_solve,
                    skip_map=args.skip_map,
                    skip_postprocess=args.skip_postprocess,
                    input_dir=args.input_dir,
                    processed_dir=args.processed_dir,
                    output_dir=args.output_dir,
                )
            )
        except GuidedRunError as exc:
            parser.exit(status=2, message=f"Erreur execution guidee: {exc}\n")

    if args.command == "evaluate":
        return _run_evaluate(args, parser)

    if args.command == "menu":
        return _run_menu(args, parser)

    if args.command == "poids":
        return _run_poids(args, parser)

    if args.command == "prepare-data":
        try:
            result = prepare_data(
                args.config,
                input_dir=args.input_dir,
                output_dir=args.output_dir,
                report=args.report,
                dry_run=args.dry_run,
                strict=args.strict,
            )
        except DataPreparationError as exc:
            parser.exit(status=2, message=f"Erreur de preparation des donnees: {exc}\n")

        if args.diagonales and not args.dry_run:
            # D-029 : diagonales i -> i (0 min) ajoutees par defaut aux CSV propres.
            diagonal = ensure_travel_time_diagonal(
                result.output_dir / "communes_clean.csv",
                result.output_dir / "temps_trajet_clean.csv",
                {
                    "commune_id": "code_commune",
                    "origin_id": "code_commune_origine",
                    "destination_id": "code_commune_pivot",
                    "travel_time_minutes": "temps_minutes",
                },
                result.report_dir / "rapport_diagonale_temps_trajet.json",
            )
            print(f"Diagonales ajoutees: {diagonal.missing_added}")

        print(f"Dossier brut: {result.input_dir}")
        print(f"Dossier propre: {result.output_dir}")
        print(f"Communes: {result.stats.get('communes_count', 0)}")
        print(f"PC: {result.stats.get('pc_count', 0)}")
        print(f"TPC: {result.stats.get('tpc_count', 0)}")
        print(f"Trajets: {result.stats.get('travel_times_count', 0)}")
        print(f"Compatibilites: {'chargees' if result.stats.get('compatibilities_loaded') else 'absentes'}")
        print(f"Anomalies bloquantes: {len(result.blocking_issues)}")
        print(f"Anomalies non bloquantes: {len(result.non_blocking_issues)}")
        if args.report and not args.dry_run:
            print(f"Rapport: {result.report_dir / 'rapport_preparation_donnees.md'}")
            print(f"Statistiques: {result.report_dir / 'statistiques_preparation_donnees.json'}")
        if args.dry_run:
            print("Dry-run: aucun fichier ecrit.")
        return 0

    try:
        config = load_config(args.config)
    except ConfigError as exc:
        parser.exit(status=2, message=f"Erreur de configuration: {exc}\n")

    if args.command == "validate-config":
        print(f"Configuration valide: {args.config}")
        return 0

    if args.command == "show-config":
        params = config.parameters
        budgets = params.formation_budgets
        print(f"Configuration: {config.metadata.get('name')} ({config.metadata.get('version')})")
        print(f"T={params.T}, Q={params.Q}, L={params.L}")
        print(f"B={budgets.B}, f={budgets.f}, k={budgets.k}")
        print(f"M_PC={params.pivot_slots.M_PC}, M_TPC={params.pivot_slots.M_TPC}")
        return 0

    if args.command == "diagnose":
        try:
            communes = load_communes(config)
            travel_times = load_travel_times(config)
            compatibilities = load_compatibilities(config)
            derived = build_derived_parameters(communes, travel_times, compatibilities, config)
            diagnostic = run_pre_solve_diagnostics(derived, config)
        except (DataLoadingError, ValueError) as exc:
            parser.exit(status=2, message=f"Erreur de donnees ou de diagnostic: {exc}\n")

        coords_available = sum(1 for commune in communes if commune.latitude is not None and commune.longitude is not None)
        print(f"Communes: {diagnostic.total_communes}")
        print(f"PC: {diagnostic.pc_count}")
        print(f"TPC: {diagnostic.tpc_count}")
        print(f"Total CC: {diagnostic.total_cc}")
        print(f"Borne minimale ceil(total_CC / Q): {diagnostic.min_required_formations}")
        print(f"Slots: {diagnostic.slot_count}")
        print(f"Trajets admissibles: {diagnostic.admissible_travel_count}")
        print(f"Communes orphelines: {len(diagnostic.orphan_communes)}")
        print(f"PC sans pivot compatible PC: {len(diagnostic.pc_without_pc_pivot)}")
        print(
            "Coherence B, f, k: "
            f"B={config.parameters.formation_budgets.B}, "
            f"f={config.parameters.formation_budgets.f}, "
            f"k={config.parameters.formation_budgets.k}"
        )
        print(f"Coordonnees carte: {coords_available}/{len(communes)}")
        if diagnostic.budget_warning:
            print(f"Alerte budget: {diagnostic.budget_warning}")
        return 0

    if args.command == "render-map":
        try:
            map_result = render_map_from_exports(
                config,
                solution_dir=args.solution_dir,
                sessions_path=args.sessions,
                assignments_path=args.assignments,
                stats_path=args.stats,
                output_path=args.output,
            )
        except (DataLoadingError, MapExportError, ValueError) as exc:
            parser.exit(status=2, message=f"Erreur de generation de carte: {exc}\n")

        print(f"Carte: {map_result.html_path}")
        print(f"Points cartographies: {map_result.mapped_points}")
        print(f"Communes sans coordonnees: {map_result.missing_coordinates}")
        print("Solveur: non relance")
        return 0

    if args.command == "postprocess-business-rules":
        try:
            result = postprocess_business_rules(
                input_dir=args.input_dir,
                config=config,
                output_dir=args.output_dir,
                min_travel_time_gain_min=args.min_travel_time_gain_min,
            )
        except (DataLoadingError, PostprocessError, ValueError) as exc:
            parser.exit(status=2, message=f"Erreur de post-traitement metier: {exc}\n")

        print("Business post-processing completed.")
        print(f"Proposals written to: {result.proposals_csv}")
        print(f"Summary written to: {result.summary_csv}")
        print("Original optimization exports were not modified.")
        print(f"Number of proposals: {result.proposal_count}")
        print("Solveur: non relance")
        return 0

    if args.command == "solve":
        try:
            communes = load_communes(config)
            travel_times = load_travel_times(config)
            compatibilities = load_compatibilities(config)
            derived = build_derived_parameters(communes, travel_times, compatibilities, config)
            model_bundle = build_model(derived, config)
            result = solve_model(model_bundle, config)
            solution = None
            validation_report = None
            if result.status in {"OPTIMAL", "FEASIBLE"}:
                solution = extract_solution(model_bundle, result, communes, config)
                validation_report = validate_solution(solution, model_bundle, config)
                if args.export:
                    export_result = export_solution(
                        solution,
                        validation_report,
                        model_bundle,
                        config,
                        args.config,
                        communes,
                        args.output_dir,
                    )
                if args.map:
                    map_result = export_solution_map(
                        solution,
                        validation_report,
                        model_bundle,
                        config,
                        communes,
                        args.output_dir,
                    )
        except (
            DataLoadingError,
            ExportError,
            MapExportError,
            SolutionExtractionError,
            SolutionValidationError,
            ValueError,
        ) as exc:
            parser.exit(status=2, message=f"Erreur de donnees ou de modele: {exc}\n")

        print(f"Statut: {result.status}")
        if solution is not None and validation_report is not None:
            print(f"Objectif total: {solution.objective.objectif_total}")
            print(f"Sessions ouvertes: {len(solution.sessions)}")
            print(f"Communes affectees: {len(solution.assignments)}")
            print(f"Total CC: {validation_report.total_cc}")
            print("Validation: OK")
            if args.export:
                print(f"Exports: {export_result.sessions_csv.parent.parent}")
            if args.map:
                print(f"Carte: {map_result.html_path}")
        elif result.objective_value is not None:
            print(f"Objectif: {result.objective_value}")
        print(f"Temps solveur: {result.wall_time_seconds:.3f}s")
        return 0

    if args.command == "solve-relaxed":
        try:
            communes = load_communes(config)
            travel_times = load_travel_times(config)
            compatibilities = load_compatibilities(config)
            relaxation_result = run_relaxation_workflow(config, communes, travel_times, compatibilities)
            relaxation_paths = export_relaxation_reports(relaxation_result, args.config, args.output_dir)

            export_result = None
            map_result = None
            if args.export and relaxation_result.final_solution is not None:
                final_config_path = relaxation_paths.get("final_config", args.config)
                export_result = export_solution(
                    relaxation_result.final_solution,
                    relaxation_result.final_validation_report,
                    relaxation_result.final_model_bundle,
                    relaxation_result.final_config,
                    final_config_path,
                    communes,
                    args.output_dir,
                )
                if args.map:
                    map_result = export_solution_map(
                        relaxation_result.final_solution,
                        relaxation_result.final_validation_report,
                        relaxation_result.final_model_bundle,
                        relaxation_result.final_config,
                        communes,
                        args.output_dir,
                    )
        except (
            DataLoadingError,
            ExportError,
            MapExportError,
            SolutionExtractionError,
            SolutionValidationError,
            ValueError,
        ) as exc:
            parser.exit(status=2, message=f"Erreur de donnees ou de modele: {exc}\n")

        accepted = relaxation_result.accepted_attempt
        print(f"Tentatives: {len(relaxation_result.attempts)}")
        print(f"Solution acceptee: {'oui' if accepted else 'non'}")
        if accepted is not None:
            print(f"Niveau retenu: {accepted.level} ({accepted.level_name})")
            print(f"Statut solveur: {accepted.solver_status}")
            print(f"Objectif total: {accepted.objective_total}")
        print(f"Journal: {relaxation_paths['journal']}")
        print(f"Rapport: {relaxation_paths['report']}")
        if "final_config" in relaxation_paths:
            print(f"Configuration finale: {relaxation_paths['final_config']}")
        if export_result is not None:
            print(f"Exports: {export_result.sessions_csv.parent.parent}")
        if map_result is not None:
            print(f"Carte: {map_result.html_path}")
        return 0

    if args.command == "reassign":
        return _run_reassign(args, parser)

    parser.error(f"Commande inconnue: {args.command}")
    return 2




def _run_evaluate(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    """Evalue chaque solution, ecrit les bilans et le tableau comparatif."""

    try:
        config = load_config(args.config)
        communes = load_communes(config)
        travel_times = load_travel_times(config)
        compatibilities = load_compatibilities(config)
    except (ConfigError, DataLoadingError) as exc:
        parser.exit(status=2, message=f"Erreur de chargement: {exc}. Lancer d'abord prepare-data.\n")
    if args.min_cc is not None:
        config = dataclasses.replace(
            config, parameters=dataclasses.replace(config.parameters, L=args.min_cc)
        )
        print(f"Remplissage minimal L remplace par {args.min_cc} pour l'evaluation.")

    results = []
    for spec in args.solution:
        name, sep, path = spec.partition("=")
        if not sep:
            name, path = Path(spec).stem, spec
        try:
            rows = read_assignments(Path(path))
        except EvaluationError as exc:
            parser.exit(status=2, message=f"Erreur d'evaluation: {exc}\n")
        result = evaluate_solution(
            name, rows, communes, travel_times, config, source=path, compatibilities=compatibilities
        )
        write_evaluation(result, args.output_dir)
        results.append(result)
        verdict = "realisable" if result.is_feasible else "NON realisable"
        print(
            f"{name}: {verdict}, {result.indicators['communes_affectees']} communes affectees, "
            f"{result.indicators['sessions']} sessions, temps moyen {result.indicators['temps_moyen_min']} min, "
            f"objectif {result.objective['total']}"
        )
    paths = write_comparison(results, args.output_dir)
    print(f"Comparaison: {paths['markdown']}")
    return 0


def _run_reassign(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    """Reaffecte les communes aux sessions d'une solution existante (flot de cout minimal)."""

    try:
        config = load_config(args.config)
        communes = load_communes(config)
        travel_times = load_travel_times(config)
        compatibilities = load_compatibilities(config)
        rows = read_assignments(args.solution)
    except (ConfigError, DataLoadingError) as exc:
        parser.exit(status=2, message=f"Erreur de chargement: {exc}. Lancer d'abord prepare-data.\n")
    except EvaluationError as exc:
        parser.exit(status=2, message=f"Erreur de lecture de la solution: {exc}\n")
    by_id = {commune.commune_id: commune for commune in communes}
    rows = [_match_codes(row, by_id) for row in rows]
    try:
        sessions = modifier_sessions(sessions_depuis_solution(rows, communes), args.fermer, args.ouvrir, communes)
        derived = build_derived_parameters(communes, travel_times, compatibilities, config)
        result = reaffecter(derived, config, sessions)
    except ErreurReaffectation as exc:
        parser.exit(status=2, message=f"Erreur de reaffectation: {exc}\n")
    depart = {row.commune_id: row.session_id for row in rows}
    paths = ecrire_reaffectation(result, communes, derived, args.output_dir, depart, source=str(args.solution))
    non_affectees = sum(1 for session_id in result.affectation.values() if session_id is None)
    print(
        f"Reaffectation : {len(result.sessions)} sessions, {non_affectees} commune(s) non affectee(s), "
        f"{len(result.deficits)} session(s) sous L, objectif {result.objectif['total']}."
    )
    for alerte in result.alertes:
        print(f"Alerte : {alerte}")
    print(f"Solution : {paths['assignments']}")
    print(f"Bilan : {paths['markdown']}")
    return 0


def _run_menu(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    """Resout les profils du menu, valide et exporte chaque solution, ecrit menu.md."""

    try:
        config = load_config(args.config)
        communes = load_communes(config)
        travel_times = load_travel_times(config)
        compatibilities = load_compatibilities(config)
        derived = build_derived_parameters(communes, travel_times, compatibilities, config)
        resultats = resoudre_menu(
            derived,
            config,
            communes,
            profils=args.profil,
            temps_par_etape=args.temps_par_etape,
            tolerance_pct=args.tolerance,
        )
    except (ConfigError, DataLoadingError, SolutionExtractionError, ValueError) as exc:
        parser.exit(status=2, message=f"Erreur du menu: {exc}\n")

    for r in resultats:
        if r.solution is None:
            print(f"{r.profil.nom}: pas de solution ({r.etapes[-1].statut if r.etapes else '-'})")
            continue
        ind = r.indicateurs
        print(
            f"{r.profil.nom}: {ind['sessions']} sessions, temps moyen {ind['temps_moyen_min']} min, "
            f"pire {ind['temps_max_min']} min, objectif {ind['objectif_pondere']}, "
            f"validation {'OK' if r.validation_ok else 'ECHEC'}"
        )
        if r.erreur_validation:
            print(f"  {r.erreur_validation}")
        if r.validation_ok and (args.export or args.map):
            dossier = args.output_dir / r.profil.nom
            report = validate_solution(r.solution, r.bundle, config)
            if args.export:
                export_solution(r.solution, report, r.bundle, config, args.config, communes, dossier)
            if args.map:
                export_solution_map(r.solution, report, r.bundle, config, communes, dossier)
    paths = ecrire_menu(resultats, args.output_dir, args.tolerance)
    print(f"Menu: {paths['markdown']}")
    return 0


def _run_poids(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    """Apprend des poids compatibles avec les comparaisons fournies."""

    try:
        config = load_config(args.config)
        solutions = lire_menu(args.menu) if args.menu else {}
        for chemin in args.evaluation:
            nom, valeurs = lire_evaluation(chemin)
            solutions[nom] = valeurs
        preferences = lire_preferences(args.preferences) if args.preferences else []
        if args.inverse:
            preferences += preferences_inverses(args.inverse, solutions)
        resultat = poids_compatibles(solutions, preferences)
    except (ConfigError, ErreurPoids, OSError, KeyError) as exc:
        parser.exit(status=2, message=f"Erreur des poids: {exc}\n")

    w = config.parameters.objective_weights
    chemin = ecrire_poids(resultat, solutions, args.output_dir, {"w_t": w.w_t, "w_e": w.w_e, "w_m": w.w_m})
    (args.output_dir / "poids.json").write_text(
        json.dumps(resultat_en_dict(resultat), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"Comparaisons respectees: {len(resultat.respectees)}/{len(resultat.respectees) + len(resultat.violees)}")
    print(f"Coherent: {'oui' if resultat.coherent else 'non'} (marge {resultat.marge})")
    for critere, valeur in resultat.equivalents_trajet.items():
        print(f"  1 {critere} = {valeur} minutes x CC")
    print(f"Bilan: {chemin}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
