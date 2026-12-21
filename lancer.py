#!/usr/bin/env python3
"""Lanceur unique des méthodes de répartition des CC en formations.

Usage :

    python lancer.py                 # liste des méthodes
    python lancer.py cp-sat          # méthode recommandée (modèle exact)
    python lancer.py glouton-repare  # meilleure heuristique
    python lancer.py comparer        # tableau comparatif de toutes les solutions

Chaque méthode écrit ses fichiers dans ``sorties/<méthode>/`` puis est
évaluée avec les règles du modèle CP-SAT (``sorties/<méthode>/evaluation/``),
pour que toutes les solutions soient comparables. Seule la bibliothèque
standard est utilisée ici : les calculs sont faits par les deux paquets de
``code/`` (installation : ``04-outils/installation.md``).
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

RACINE = Path(__file__).resolve().parent
OPTIMISEUR = RACINE / "code" / "optimiseur"
TEMPS_TRAJET = RACINE / "code" / "temps-trajet"
SORTIES = RACINE / "sorties"
RESULTATS_STAGE = RACINE / "05-resultats" / "fichiers-stage"


@dataclass(frozen=True)
class Methode:
    """Une méthode lançable et l'endroit où trouver sa solution."""

    nom: str
    famille: str
    resume: str
    duree: str
    recommandee: bool = False


METHODES = [
    Methode(
        "cp-sat",
        "Modèle exact",
        "Modèle CP-SAT complet (contraintes C-01 à C-09, objectif pondéré). Solution de référence.",
        "20 min par défaut (--temps)",
        True,
    ),
    Methode(
        "cp-sat-assoupli",
        "Modèle exact",
        "CP-SAT avec assouplissement hiérarchique A-1 à A-8 si le modèle strict est infaisable.",
        "jusqu'à plusieurs fois 20 min",
    ),
    Methode(
        "menu",
        "Modèle exact",
        "Menu de 4 solutions contrastées (référence, moins de sessions, trajet total minimal, "
        "pire trajet minimal), à présenter au SES. --temps = limite de chaque étape.",
        "jusqu'à 7 étapes × 5 min par défaut (--temps)",
    ),
    Methode(
        "mini-test",
        "Modèle exact",
        "CP-SAT sur une instance de 2 communes : vérifie l'installation.",
        "quelques secondes",
    ),
    Methode(
        "reaffectation",
        "Amélioration",
        "Garde les sessions d'une solution (--depart, CP-SAT par défaut) et réaffecte toutes les communes "
        "à l'optimum (flot de coût minimal).",
        "quelques secondes",
    ),
    Methode(
        "glouton-repare",
        "Heuristique",
        "Glouton de juin puis réparation locale stricte (automatise la correction manuelle de juin).",
        "moins d'une minute",
    ),
    Methode(
        "glouton",
        "Heuristique",
        "Glouton de juin : pivots PC par k-medoids, complément TPC, quelques formations TPC.",
        "quelques secondes",
    ),
    Methode(
        "glouton-22juin",
        "Heuristique",
        "Version du 22 juin du glouton (pivots de plus de 1 500 habitants).",
        "quelques secondes",
    ),
    Methode(
        "k-medoids", "Regroupement", "k-medoids sur toutes les communes (sans capacité).", "quelques secondes"
    ),
    Methode(
        "k-medoids-pc", "Regroupement", "k-medoids sur les PC, taille de groupe limitée.", "quelques secondes"
    ),
    Methode(
        "pc-complement-tpc", "Regroupement", "Groupes PC complétés par des TPC proches.", "quelques secondes"
    ),
    Methode(
        "pc-tpc-equilibre",
        "Regroupement",
        "Variante équilibrée avec quelques groupes TPC.",
        "quelques secondes",
    ),
    Methode(
        "kmeans-23juin",
        "Regroupement",
        "k-means sur profils de temps de trajet (23 juin).",
        "quelques secondes",
    ),
    Methode(
        "manuel-juin",
        "Archive",
        "Solution corrigée à la main le 18 juin (réévaluée, pas recalculée).",
        "instantané",
    ),
    Methode(
        "reference-juillet",
        "Archive",
        "Solution CP-SAT de référence du 09/07/2026 (réévaluée, pas recalculée).",
        "instantané",
    ),
]

ARCHIVES = {
    "manuel-juin": RESULTATS_STAGE
    / "heuristiques"
    / "sandbox_cc_optimization"
    / "04_manual_strict"
    / "manual_strict_mvf14_assignments.csv",
    "reference-juillet": RESULTATS_STAGE
    / "cp-sat"
    / "run-final-2026-07-09"
    / "solutions"
    / "communes_affectees.csv",
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="lancer.py",
        description="Lance une méthode de répartition et l'évalue avec les règles du modèle.",
    )
    parser.add_argument(
        "methode", nargs="?", help="Méthode à lancer, 'comparer', 'preparer' ou rien pour la liste."
    )
    parser.add_argument(
        "--temps", type=int, default=None, help="CP-SAT : limite de temps en secondes (config : 1200)."
    )
    parser.add_argument("--coeurs", type=int, default=None, help="CP-SAT : nombre de cœurs (config : 8).")
    parser.add_argument(
        "--sans-diagonales",
        action="store_true",
        help="CP-SAT : ne pas ajouter les trajets commune → elle-même (Q13).",
    )
    parser.add_argument(
        "--capacite", type=int, default=14, help="Heuristiques : CC maximum par formation (Q)."
    )
    parser.add_argument(
        "--temps-max", type=float, default=60.0, help="Heuristiques : trajet maximal en minutes (T)."
    )
    parser.add_argument(
        "--min-cc",
        type=int,
        default=None,
        help=(
            "Remplissage minimal en CC (L). Heuristiques : 6 par défaut. Évaluation : L de la "
            "configuration (6), sauf `manuel-juin` jugée avec 5 comme en juin 2026."
        ),
    )
    parser.add_argument(
        "--depart",
        default=None,
        help=(
            "Réaffectation : solution dont on garde les sessions, nom de méthode (cp-sat, "
            "reference-juillet...) ou fichier CSV. Par défaut sorties/cp-sat, sinon reference-juillet."
        ),
    )
    parser.add_argument(
        "--fermer", action="append", default=[], metavar="ID_SESSION", help="Réaffectation : session à fermer."
    )
    parser.add_argument(
        "--ouvrir",
        action="append",
        default=[],
        metavar="PIVOT[:TYPE]",
        help="Réaffectation : session à ouvrir sur ce pivot (PC par défaut), ex. 69123:TPC.",
    )
    args = parser.parse_args(argv)

    if not args.methode:
        afficher_liste()
        return 0
    if args.methode == "comparer":
        return comparer(args.min_cc)
    if args.methode == "preparer":
        return preparer(diagonales=not args.sans_diagonales)
    methode = next((m for m in METHODES if m.nom == args.methode), None)
    if methode is None:
        print(f"Méthode inconnue : {args.methode}\n")
        afficher_liste()
        return 2
    sortie = SORTIES / methode.nom
    if methode.nom == "mini-test":
        return mini_test(sortie)
    if methode.nom == "menu":
        return lancer_menu(args, sortie)
    solution = LANCEURS[methode.nom](args, sortie)
    if solution is None:
        return 1
    min_cc = args.min_cc
    if min_cc is None and methode.nom == "manuel-juin":
        min_cc = 5  # règle utilisée en juin 2026 (mincc5)
    return evaluer({methode.nom: solution}, sortie / "evaluation", min_cc)


def afficher_liste() -> None:
    print("Méthodes disponibles (python lancer.py <méthode>) :\n")
    famille = None
    for m in METHODES:
        if m.famille != famille:
            famille = m.famille
            print(f"  {famille}")
        marque = " ★ recommandée" if m.recommandee else ""
        print(f"    {m.nom:<20} {m.resume} [{m.duree}]{marque}")
    print("\n  Outils")
    print(f"    {'preparer':<20} Prépare les données de donnees/brutes/ pour le CP-SAT et l'évaluation.")
    print(
        f"    {'comparer':<20} Évalue toutes les solutions de sorties/ et les archives, tableau comparatif."
    )
    print("\nGuide : 04-outils/methodes-de-resolution.md")


# -- exécution des paquets -------------------------------------------------


def executer(dossier: Path, *arguments: str) -> bool:
    commande = [sys.executable, "-m", *arguments]
    print(f"$ (cd {dossier.relative_to(RACINE)}) {' '.join(commande[1:])}")
    resultat = subprocess.run(commande, cwd=dossier)
    if resultat.returncode != 0:
        print(f"Échec (code {resultat.returncode}).")
    return resultat.returncode == 0


def optimiseur(*arguments: str) -> bool:
    return executer(OPTIMISEUR, "cc_formation_optimizer", *arguments)


def bac_a_sable(*arguments: str) -> bool:
    return executer(TEMPS_TRAJET, "travel_times", "bac-a-sable", *arguments)


def preparer(diagonales: bool = True) -> int:
    options = ["prepare-data", "--report"] + ([] if diagonales else ["--sans-diagonales"])
    return 0 if optimiseur(*options) else 1


def dernier(dossier: Path, motif: str) -> Path | None:
    fichiers = sorted(dossier.glob(motif), key=lambda p: p.stat().st_mtime)
    if not fichiers:
        print(f"Aucun fichier {motif} dans {dossier}.")
        return None
    return fichiers[-1]


# -- méthodes --------------------------------------------------------------


def lancer_cp_sat(args: argparse.Namespace, sortie: Path, assoupli: bool = False) -> Path | None:
    if preparer(diagonales=not args.sans_diagonales) != 0:
        return None
    config = OPTIMISEUR / "config" / "config_ear2027.yaml"
    if args.temps or args.coeurs:
        config = _config_temporaire(config, args.temps, args.coeurs)
    commande = "solve-relaxed" if assoupli else "solve"
    if not optimiseur(commande, "--config", str(config), "--export", "--map", "--output-dir", str(sortie)):
        return None
    return sortie / "solutions" / "communes_affectees.csv"


def _config_temporaire(source: Path, temps: int | None, coeurs: int | None) -> Path:
    texte = source.read_text(encoding="utf-8")
    if temps:
        texte = _remplacer(texte, "time_limit_seconds", temps)
    if coeurs:
        texte = _remplacer(texte, "num_workers", coeurs)
    cible = source.parent / "_run_tmp.yaml"
    cible.write_text(texte, encoding="utf-8")
    return cible


def _remplacer(texte: str, cle: str, valeur: int) -> str:
    lignes = []
    for ligne in texte.splitlines():
        if ligne.strip().startswith(f"{cle}:"):
            ligne = ligne.split(":")[0] + f": {valeur}"
        lignes.append(ligne)
    return "\n".join(lignes) + "\n"


def mini_test(sortie: Path) -> int:
    config = "tests/fixtures/config_minimal.yaml"
    if not optimiseur("solve", "--config", config, "--export", "--output-dir", str(sortie)):
        return 1
    menu = ["menu", "--config", config, "--temps-par-etape", "10", "--output-dir", str(sortie / "menu")]
    if not optimiseur(*menu):
        return 1
    print("Mini-test réussi : OR-Tools, le modèle et le menu fonctionnent.")
    return 0


def lancer_menu(args: argparse.Namespace, sortie: Path) -> int:
    """Menu de solutions contrastées (02-modele/menu-de-solutions.md), puis évaluation commune."""

    if preparer(diagonales=not args.sans_diagonales) != 0:
        return 1
    config = OPTIMISEUR / "config" / "config_ear2027.yaml"
    if args.coeurs:
        config = _config_temporaire(config, None, args.coeurs)
    options = ["menu", "--config", str(config), "--export", "--map", "--output-dir", str(sortie)]
    options += ["--temps-par-etape", str(args.temps or 300)]
    if not optimiseur(*options):
        return 1
    return evaluer(solutions_menu(), sortie / "evaluation")


def solutions_menu() -> dict[str, Path]:
    """Solutions déjà produites par le menu, nommées menu-<profil>."""

    dossier = SORTIES / "menu"
    if not dossier.exists():
        return {}
    return {
        f"menu-{f.parent.parent.name}": f for f in sorted(dossier.glob("*/solutions/communes_affectees.csv"))
    }


def _heuristique(args: argparse.Namespace) -> list[str]:
    min_cc = 6 if args.min_cc is None else args.min_cc
    return ["--mvf", str(args.capacite), "--ttm", f"{args.temps_max:g}", "--min-cc", str(min_cc)]


def lancer_glouton(args: argparse.Namespace, sortie: Path) -> Path | None:
    if not bac_a_sable("optimize-cc", *_heuristique(args), "--output-dir", str(sortie)):
        return None
    return dernier(sortie, "*_assignments.csv")


def lancer_glouton_repare(args: argparse.Namespace, sortie: Path) -> Path | None:
    brut = sortie / "1-glouton"
    if not bac_a_sable("optimize-cc", *_heuristique(args), "--output-dir", str(brut)):
        return None
    if not bac_a_sable(
        "repair-cc",
        *_heuristique(args),
        "--input-dir",
        str(brut),
        "--output-dir",
        str(sortie / "2-reparation"),
    ):
        return None
    return dernier(sortie / "2-reparation", "*_assignments.csv")


def _simple(commande: str, *options: str):
    def lancer(args: argparse.Namespace, sortie: Path) -> Path | None:
        if not bac_a_sable(commande, *options, "--output-dir", str(sortie)):
            return None
        return dernier(sortie, "*_assignments.csv")

    return lancer


def lancer_glouton_22juin(args: argparse.Namespace, sortie: Path) -> Path | None:
    return _simple("optimize-cc-version22juin", *_heuristique(args))(args, sortie)


def _archive(nom: str):
    def lancer(args: argparse.Namespace, sortie: Path) -> Path | None:
        fichier = ARCHIVES[nom]
        if not fichier.exists():
            print(f"Archive introuvable : {fichier}")
            return None
        if preparer() != 0:
            return None
        return fichier

    return lancer


def lancer_reaffectation(args: argparse.Namespace, sortie: Path) -> Path | None:
    depart = _depart(args.depart)
    if depart is None:
        return None
    if not (OPTIMISEUR / "data" / "processed" / "communes_clean.csv").exists() and preparer() != 0:
        return None
    options = ["reassign", "--solution", str(depart), "--output-dir", str(sortie)]
    for session in args.fermer:
        options += ["--fermer", session]
    for pivot in args.ouvrir:
        options += ["--ouvrir", pivot]
    if not optimiseur(*options):
        return None
    return sortie / "solutions" / "communes_affectees.csv"


def _depart(nom: str | None) -> Path | None:
    if nom is None:
        fichier = solution_existante("cp-sat") or solution_existante("reference-juillet")
    elif Path(nom).exists():
        fichier = Path(nom).resolve()
    else:
        fichier = solution_existante(nom)
    if fichier is None:
        print(f"Solution de départ introuvable : {nom or 'cp-sat ou reference-juillet'}.")
        return None
    print(f"Départ : {fichier}")
    return fichier


LANCEURS = {
    "cp-sat": lancer_cp_sat,
    "cp-sat-assoupli": lambda a, s: lancer_cp_sat(a, s, assoupli=True),
    "reaffectation": lancer_reaffectation,
    "glouton-repare": lancer_glouton_repare,
    "glouton": lancer_glouton,
    "glouton-22juin": lancer_glouton_22juin,
    "k-medoids": lambda a, s: _simple("cluster", "--k", "50", "--max-minutes", f"{a.temps_max:g}")(a, s),
    "k-medoids-pc": _simple("cluster-pc"),
    "pc-complement-tpc": lambda a, s: _simple("cluster-pc-fill", "--fill-max-minutes", f"{a.temps_max:g}")(
        a, s
    ),
    "pc-tpc-equilibre": _simple("cluster-pc-fill-balanced"),
    "kmeans-23juin": _simple("cluster-version23juin"),
    "manuel-juin": _archive("manuel-juin"),
    "reference-juillet": _archive("reference-juillet"),
}


# -- évaluation ------------------------------------------------------------


def evaluer(solutions: dict[str, Path], dossier: Path, min_cc: int | None = None) -> int:
    if not (OPTIMISEUR / "data" / "processed" / "communes_clean.csv").exists() and preparer() != 0:
        return 1
    options = []
    for nom, fichier in solutions.items():
        options += ["--solution", f"{nom}={fichier}"]
    if min_cc is not None:
        options += ["--min-cc", str(min_cc)]
    ok = optimiseur("evaluate", *options, "--output-dir", str(dossier))
    if ok:
        print(f"\nBilan : {dossier / 'comparaison.md'}")
    return 0 if ok else 1


def solution_existante(nom: str) -> Path | None:
    """Fichier de solution déjà produit par une méthode (ou archive), sinon None."""

    if nom in ARCHIVES:
        return ARCHIVES[nom] if ARCHIVES[nom].exists() else None
    if nom.startswith("cp-sat") or nom == "reaffectation":
        fichier = SORTIES / nom / "solutions" / "communes_affectees.csv"
        return fichier if fichier.exists() else None
    dossier = SORTIES / nom / "2-reparation" if nom == "glouton-repare" else SORTIES / nom
    return dernier(dossier, "*_assignments.csv") if dossier.exists() else None


def comparer(min_cc: int | None = None) -> int:
    solutions: dict[str, Path] = {}
    for m in METHODES:
        if m.nom in ("mini-test", "menu"):
            continue
        fichier = solution_existante(m.nom)
        if fichier:
            solutions[m.nom] = fichier
    solutions.update(solutions_menu())
    print("Solutions comparées : " + ", ".join(solutions))
    return evaluer(solutions, SORTIES / "comparaison", min_cc)

if __name__ == "__main__":
    raise SystemExit(main())
