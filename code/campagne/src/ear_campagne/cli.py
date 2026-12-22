"""Commande ``ear`` : controle du fichier des communes (etape 2).

Exemples ::

    ear controler communes_ear2028.ods --annee 2028
    ear controler communes_ear2028.ods --annee 2028 --hors-ligne
    ear campagne 2028 communes_ear2028.ods
    ear campagne 2028 communes_ear2028.ods --lieu 38185 --lieu 01004:TPC  # lieux imposes
    ear campagne essai communes.csv        # essai : campagnes/essais/, hors historique
    ear referentiel --depuis-ods donnees/brutes/cities_geocoded.ods
    ear trajets-region --compter             # compte ce qui reste a calculer
    ear trajets-region --max-paires 150000   # une nuit environ (5 requetes/s)
    ear trajets-region --recalculer 38185    # route modifiee : refaire ses trajets
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

from ear_campagne.campagne import Parametres, controler_et_enrichir, lancer_campagne
from ear_campagne.communes import ESSAI, Anomalie
from ear_campagne.libelles import LIBELLES, VALEURS_PAR_DEFAUT
from ear_campagne.lieux import LieuImpose
from ear_campagne.referentiel import (
    Referentiel,
    ecrire_communes_enrichies,
    importer_communes_geocodees,
)


def annee_ou_essai(texte: str) -> int | str:
    """Une annee (``2028``) ou ``essai`` (sans historique)."""

    if texte.strip().lower() in (ESSAI, "test"):
        return ESSAI
    try:
        return int(texte)
    except ValueError:
        raise argparse.ArgumentTypeError("année (ex. 2028) ou « essai » attendu") from None


def lieu_impose(texte: str) -> LieuImpose:
    try:
        return LieuImpose.lire(texte)
    except ValueError as erreur:
        raise argparse.ArgumentTypeError(str(erreur)) from None


def racine_depot(depart: Path | None = None) -> Path:
    """Dossier du depot (celui qui contient ``AGENTS.md``), sinon le dossier courant."""

    courant = (depart or Path.cwd()).resolve()
    for dossier in (courant, *courant.parents):
        if (dossier / "AGENTS.md").exists():
            return dossier
    return courant


def chemin_referentiel_defaut() -> Path:
    return racine_depot() / "campagnes" / "referentiel" / "communes_geo.csv"


def _afficher(titre: str, anomalies: list[Anomalie]) -> None:
    if anomalies:
        print(f"\n{titre} ({len(anomalies)}) :")
        for anomalie in anomalies:
            print(f"  - {anomalie}")


def commande_controler(args: argparse.Namespace) -> int:
    fichier = Path(args.fichier)
    bilan = controler_et_enrichir(fichier, args.annee, Path(args.referentiel), hors_ligne=args.hors_ligne)
    erreurs = bilan.erreurs
    alertes = [a for a in bilan.anomalies if not a.bloquante]
    print(f"Fichier : {fichier.name} (campagne {args.annee})")
    print(f"Communes acceptées : {len(bilan.communes)}")
    if bilan.communes:
        pc = sum(1 for c in bilan.communes if c.categorie == "PC")
        depuis_api = sum(1 for c in bilan.communes if c.source_population == "geo.api.gouv.fr")
        print(f"  dont PC : {pc}, TPC : {len(bilan.communes) - pc}")
        print(f"  population prise sur geo.api.gouv.fr : {depuis_api} commune(s)")
    _afficher("Erreurs à corriger", erreurs)
    _afficher("Alertes", alertes)
    if erreurs:
        print("\nRésultat : fichier refusé.")
        return 1
    if args.sortie:
        sortie = Path(args.sortie) / "communes_enrichies.csv"
        ecrire_communes_enrichies(sortie, bilan.communes)
        print(f"\nÉcrit : {sortie}")
    print("\nRésultat : fichier accepté.")
    return 0


def commande_campagne(args: argparse.Namespace) -> int:
    parametres = Parametres(T=args.trajet_max, Q=args.max_cc, L=args.min_cc, f=args.sessions_pc,
                            k=args.sessions_tpc, remarque=args.remarque or "",
                            lieux_imposes=list(dict.fromkeys(args.lieu or [])))
    return lancer_campagne(
        Path(args.fichier), args.annee, parametres, racine_depot(),
        hors_ligne=args.hors_ligne, sans_optimisation=args.sans_optimisation,
        temps_limite=args.temps, campagnes=Path(args.dossier) if args.dossier else None,
    )


def commande_referentiel(args: argparse.Namespace) -> int:
    import pandas as pd

    tableau = pd.read_excel(args.depuis_ods, engine="odf", dtype=str, keep_default_na=False)
    infos = importer_communes_geocodees(tableau.to_dict("records"), args.date or date.today().isoformat())
    referentiel = Referentiel.charger(Path(args.referentiel))
    n = referentiel.ajouter(infos)
    referentiel.enregistrer(Path(args.referentiel))
    print(f"{n} commune(s) importée(s) ; référentiel : {len(referentiel)} commune(s) dans {args.referentiel}")
    return 0


def commande_trajets_region(args: argparse.Namespace) -> int:
    from ear_campagne.region import DEPARTEMENTS_ARA, precalculer

    departements = tuple(d.strip() for d in args.departements.split(",")) if args.departements else DEPARTEMENTS_ARA
    precalculer(racine_depot(), departements, rayon_km=args.rayon_km, pop_min_lieu=args.pop_min_lieu,
                max_paires=args.max_paires, hors_ligne=args.hors_ligne, compter=args.compter,
                recalculer=tuple(c.strip() for c in (args.recalculer or "").split(",") if c.strip()),
                avant=args.avant,
                origines=tuple(d.strip() for d in (args.origines or "").split(",") if d.strip()))
    return 0


def construire_parseur() -> argparse.ArgumentParser:
    parseur = argparse.ArgumentParser(prog="ear", description="Campagnes annuelles EAR.")
    sous = parseur.add_subparsers(dest="commande", required=True)

    controler = sous.add_parser("controler", help="Contrôler et enrichir le fichier des communes.")
    controler.add_argument("fichier", help="communes_earAAAA.ods, .xlsx ou .csv")
    controler.add_argument("--annee", type=annee_ou_essai, required=True, help="Année de l'EAR (ex. 2028) ou essai")
    controler.add_argument("--referentiel", default=str(chemin_referentiel_defaut()))
    controler.add_argument("--hors-ligne", action="store_true", help="Ne pas appeler geo.api.gouv.fr.")
    controler.add_argument("--sortie", help="Dossier où écrire communes_enrichies.csv.")
    controler.set_defaults(fonction=commande_controler)

    campagne = sous.add_parser("campagne", help="Lancer une campagne complète (contrôle, trajets, CP-SAT).")
    campagne.add_argument("annee", type=annee_ou_essai,
                          help="Année de l'EAR (ex. 2028), ou « essai » : rien n'est gardé dans l'historique")
    campagne.add_argument("fichier", help="communes_earAAAA.ods, .xlsx ou .csv")
    for option, cle in (("--trajet-max", "T"), ("--max-cc", "Q"), ("--min-cc", "L"),
                        ("--sessions-pc", "f"), ("--sessions-tpc", "k")):
        campagne.add_argument(option, type=int, default=VALEURS_PAR_DEFAUT[cle],
                              help=f"{LIBELLES[cle]} (défaut {VALEURS_PAR_DEFAUT[cle]})")
    campagne.add_argument("--lieu", action="append", type=lieu_impose, metavar="CODE[:PC|:TPC]",
                          help="Imposer une session dans cette commune du fichier (option répétable)")
    campagne.add_argument("--remarque", help=LIBELLES["remarque"])
    campagne.add_argument("--temps", type=int, help="Limite du CP-SAT en secondes (défaut : 1200).")
    campagne.add_argument("--hors-ligne", action="store_true", help="Ni geo.api.gouv.fr ni IGN : cache seul.")
    campagne.add_argument("--sans-optimisation", action="store_true", help="Prépare tout sans lancer le CP-SAT.")
    campagne.add_argument("--dossier", help="Dossier des campagnes (défaut : campagnes/ du dépôt).")
    campagne.set_defaults(fonction=commande_campagne)

    referentiel = sous.add_parser("referentiel", help="Importer des communes géocodées dans le référentiel.")
    referentiel.add_argument("--depuis-ods", required=True, help="Ex. donnees/brutes/cities_geocoded.ods")
    referentiel.add_argument("--referentiel", default=str(chemin_referentiel_defaut()))
    referentiel.add_argument("--date", help="Date de mise à jour à inscrire (AAAA-MM-JJ).")
    referentiel.set_defaults(fonction=commande_referentiel)

    region = sous.add_parser("trajets-region",
                             help="Précalculer les trajets IGN d'une région (reprise automatique).")
    region.add_argument("--departements", help="Ex. 01,38,69 (défaut : Auvergne-Rhône-Alpes)")
    region.add_argument("--rayon-km", type=float, default=50.0,
                        help="Distance à vol d'oiseau maximale commune -> lieu (défaut 50)")
    region.add_argument("--pop-min-lieu", type=int, default=500,
                        help="Population minimale d'un lieu de formation possible (défaut 500)")
    region.add_argument("--max-paires", type=int, help="Nombre maximal de trajets à calculer cette fois-ci")
    region.add_argument("--compter", action="store_true",
                        help="Compléter le référentiel et compter les trajets à calculer, sans appeler l'IGN")
    region.add_argument("--hors-ligne", action="store_true",
                        help="Compter avec le référentiel actuel (ni geo.api.gouv.fr ni IGN)")
    region.add_argument("--recalculer", metavar="CODES",
                        help="Recalculer tous les trajets de ces communes (ex. 38185,69123), même en cache")
    region.add_argument("--avant", metavar="AAAA-MM-JJ",
                        help="Recalculer aussi les trajets calculés avant cette date")
    region.add_argument("--origines", metavar="DD,DD",
                        help="Ne calculer que les trajets au départ de ces départements, dans cet ordre")
    region.set_defaults(fonction=commande_trajets_region)
    return parseur


def main(argv: list[str] | None = None) -> int:
    args = construire_parseur().parse_args(argv)
    return args.fonction(args)


if __name__ == "__main__":
    sys.exit(main())
