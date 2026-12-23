"""Orchestration d'une campagne annuelle : ``ear campagne AAAA`` (etape 3).

Enchaine, sur l'ordinateur du referent technique : controle et enrichissement
du fichier, temps de trajet (cache commun, puis IGN pour les paires
manquantes), preparation des CSV de l'optimiseur (diagonales comprises),
CP-SAT avec assouplissements, rangement dans ``campagnes/earAAAA/``.

Seule cette etape importe les paquets ``travel_times`` et
``cc_formation_optimizer`` (et PyYAML) : le controle reste en bibliotheque
standard.
"""

from __future__ import annotations

import csv
import json
import math
import shutil
import subprocess
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from ear_campagne.classeur import ecrire_classeur
from ear_campagne.communes import ESSAI, Anomalie, controler_fichier, verifier_nom_fichier
from ear_campagne.libelles import LIBELLES, VALEURS_PAR_DEFAUT
from ear_campagne.lieux import LieuImpose, controler_lieux, controler_portee
from ear_campagne.referentiel import (
    CommuneEnrichie,
    Referentiel,
    completer_depuis_geo_api,
    ecrire_communes_enrichies,
    enrichir,
)

COLONNES_COMMUNES_OPTIMISEUR = [
    "code_commune",
    "nom_commune",
    "categorie",
    "territoire_EAR",
    "population",
    "logements",
    "latitude",
    "longitude",
]
COLONNES_TRAJETS_OPTIMISEUR = ["code_commune_origine", "code_commune_pivot", "temps_minutes"]


@dataclass
class Parametres:
    """Valeurs du formulaire (D-026). ``B`` vaut toujours ``f + k``."""

    T: int = VALEURS_PAR_DEFAUT["T"]
    Q: int = VALEURS_PAR_DEFAUT["Q"]
    L: int = VALEURS_PAR_DEFAUT["L"]
    f: int = VALEURS_PAR_DEFAUT["f"]
    k: int = VALEURS_PAR_DEFAUT["k"]
    remarque: str = ""
    lieux_imposes: list[LieuImpose] = field(default_factory=list)

    @property
    def B(self) -> int:
        return self.f + self.k

    def controler(self) -> list[Anomalie]:
        anomalies = []
        for cle in ("T", "Q", "L", "f", "k"):
            if getattr(self, cle) <= 0:
                anomalies.append(Anomalie(f"{LIBELLES[cle]} : nombre positif attendu"))
        if self.L > self.Q:
            anomalies.append(Anomalie(f"{LIBELLES['L']} supérieur au {LIBELLES['Q'].lower()}"))
        return anomalies


@dataclass
class BilanControle:
    nom_attendu: str
    communes: list[CommuneEnrichie] = field(default_factory=list)
    anomalies: list[Anomalie] = field(default_factory=list)

    @property
    def erreurs(self) -> list[Anomalie]:
        return [a for a in self.anomalies if a.bloquante]


def controler_et_enrichir(
    fichier: Path, annee: int | str, chemin_referentiel: Path, *, hors_ligne: bool
) -> BilanControle:
    """Etape 2 complete : nom du fichier, controles, geo.api.gouv.fr, enrichissement."""

    nom_attendu, alerte_nom = verifier_nom_fichier(fichier.name, annee)
    bilan = BilanControle(nom_attendu)
    if alerte_nom:
        bilan.anomalies.append(alerte_nom)
    controle = controler_fichier(fichier)
    bilan.anomalies.extend(controle.anomalies)
    if not controle.valide:
        return bilan
    referentiel = Referentiel.charger(chemin_referentiel)
    if not hors_ligne:
        avant = len(referentiel)
        bilan.anomalies.extend(
            completer_depuis_geo_api(referentiel, [c.code_commune for c in controle.communes])
        )
        if len(referentiel) > avant:
            referentiel.enregistrer(chemin_referentiel)
    bilan.communes, anomalies = enrichir(controle.communes, referentiel)
    bilan.anomalies.extend(anomalies)
    return bilan


def etiquette(annee: int | str) -> str:
    """``ear2028`` pour une campagne, ``essai`` pour un essai."""

    return ESSAI if annee == ESSAI else f"ear{annee}"


def dossier_campagne(campagnes: Path, annee: int | str) -> Path:
    """``campagnes/earAAAA``, ou ``earAAAA/essai-NN`` si l'annee a deja tourne (D-025).

    Un essai va dans ``campagnes/essais/AAAAMMJJ-HHMMSS`` (ignore par Git) :
    il ne compte pas dans l'historique des campagnes.
    """

    if annee == ESSAI:
        return campagnes / "essais" / datetime.now().strftime("%Y%m%d-%H%M%S")
    base = campagnes / f"ear{annee}"
    if not (base / "entree").exists():
        return base
    n = 2
    while (base / f"essai-{n:02d}").exists():
        n += 1
    return base / f"essai-{n:02d}"


PAGE_MINUTES_MAX = 120
"""Au-delà, les données de la page disent seulement « trop long » (construire_donnees.py)."""


def trajets_de_la_page(racine: Path, codes: set[str], T: int) -> dict[tuple[str, str], int]:
    """Trajets IGN publiés avec la page (``web/donnees/trajets``), en minutes entières.

    La copie publique du dépôt n'a pas les caches régionaux (trop lourds) : ces
    fichiers en tiennent lieu, pour ne pas redemander à l'IGN des trajets déjà
    calculés. Une paire à plus de ``PAGE_MINUTES_MAX`` y vaut
    ``PAGE_MINUTES_MAX + 1`` : elle n'est reprise que si ``T`` ne dépasse pas ce seuil.
    """

    dossier = racine / "web" / "donnees"
    if not (dossier / "communes.json").exists():
        return {}
    ordre = [c["code"] for c in json.loads((dossier / "communes.json").read_text(encoding="utf-8"))]
    trajets: dict[tuple[str, str], int] = {}
    for departement in sorted({c[:3] if c.startswith("97") else c[:2] for c in codes}):
        chemin = dossier / "trajets" / f"{departement}.json"
        if not chemin.exists():
            continue
        plat = json.loads(chemin.read_text(encoding="utf-8"))["paires"]
        for i in range(0, len(plat), 3):
            origine, destination, minutes = ordre[plat[i]], ordre[plat[i + 1]], plat[i + 2]
            if origine in codes and destination in codes and (minutes <= PAGE_MINUTES_MAX or T <= PAGE_MINUTES_MAX):
                trajets[(origine, destination)] = minutes
    return trajets


SANS_ITINERAIRE_MAX = 20
"""Au-delà, l'absence d'itinéraire vient sans doute d'une commune mal placée ou de l'IGN : on s'arrête."""


def controler_sans_itineraire(
    sans_itineraire: list[tuple[str, str]], communes: list[CommuneEnrichie]
) -> list[Anomalie]:
    """Une alerte par trajet écarté, ou une seule erreur s'il y en a trop."""

    noms = {c.code_commune: f"{c.nom_commune} ({c.code_commune})" for c in communes}
    if len(sans_itineraire) > SANS_ITINERAIRE_MAX:
        frequentes = Counter(code for paire in sans_itineraire for code in paire).most_common(3)
        return [Anomalie(f"{len(sans_itineraire)} trajets sans itinéraire à l'IGN ({SANS_ITINERAIRE_MAX} acceptés au plus) : "
                         "vérifier la position de " + ", ".join(noms[code] for code, _ in frequentes))]
    return [Anomalie(f"Aucun itinéraire trouvé entre {noms[o]} et {noms[d]} : ce trajet est écarté.", bloquante=False)
            for o, d in sorted(sans_itineraire)]


def plafond_trajets(T: int, assouplissement: dict) -> int:
    """Plus long trajet que l'optimiseur pourra accepter, assouplissement A-4 compris."""

    from cc_formation_optimizer.config import relaxed_T_values

    return max([T, *(relaxed_T_values(T, assouplissement) if assouplissement.get("enabled", True) else [])])


def trajets_depuis_cache(
    communes: list[CommuneEnrichie], racine: Path, T: int, *, hors_ligne: bool, plafond: int | None = None
) -> tuple[list[tuple[str, str, int]], dict[str, int], list[Anomalie]]:
    """Paires orientees a ``plafond`` minutes au plus (``T`` par defaut), diagonales a 0 comprises.

    Le plafond ne change pas les trajets demandes a l'IGN : les candidats sont
    les communes les plus proches, quel que soit ``T``. Il depasse ``T`` pour que
    l'assouplissement du trajet maximal (A-4) ait des trajets a ajouter ;
    l'optimiseur filtre lui-meme par ``T``. Si ``T`` ne depasse pas
    ``PAGE_MINUTES_MAX`` mais que le plafond le depasse, les trajets de la page
    s'arretent a ``PAGE_MINUTES_MAX`` : au-dela, leur duree n'est pas connue.

    Une paire sans itineraire selon l'IGN est ecartee avec une alerte (anomalie
    non bloquante) ; toute autre panne arrete le calcul.

    Sources, dans l'ordre : cache commun (``campagnes/trajets/cache_trajets.csv``)
    et precalcul regional, puis donnees de la page. Le cache commun est complete par
    l'IGN pour les candidats absents ou perimes, sauf hors ligne : on s'arrete
    alors avec le nombre de trajets manquants. Les minutes sont arrondies au
    superieur, comme dans ``prepare-data``.
    """

    from travel_times.config import load_settings
    from travel_times.models import CityRecord
    from travel_times.pipeline import compute_shared_routes
    from travel_times.shared_cache import SharedRouteCache

    settings = load_settings(racine / "code" / "temps-trajet" / "config" / "settings.yml")
    if not hors_ligne:
        settings.runtime.mode = "ign"
        settings.runtime.allow_network = True
    villes = [
        CityRecord(
            insee_code=c.code_commune,
            name=c.nom_commune,
            commune_type=c.categorie,
            lat=c.latitude,
            lon=c.longitude,
            population=c.population,
            geocode_status="ok",
        )
        for c in communes
    ]
    codes = {c.code_commune for c in communes}
    page = trajets_de_la_page(racine, codes, T)
    sans_itineraire: list[tuple[str, str]] = []
    rapport = compute_shared_routes(villes, settings, dry_run=hors_ligne, known=page.keys(), no_path=sans_itineraire)
    for _ in range(2):  # les succès sont gardés : seuls les échecs passagers de l'IGN sont repris
        if not rapport.get("failed"):
            break
        calcules = rapport["computed"]
        rapport = compute_shared_routes(villes, settings, known=page.keys() | set(sans_itineraire),
                                        no_path=sans_itineraire)
        rapport["computed"] += calcules
    if hors_ligne and rapport["missing_or_expired"]:
        return [], rapport, [
            Anomalie(
                f"{rapport['missing_or_expired']} trajet(s) absent(s) du cache : relancer sans"
                " --hors-ligne pour les calculer avec l'IGN"
            )
        ]
    if rapport.get("failed"):
        return [], rapport, [Anomalie(f"{rapport['failed']} trajet(s) IGN en échec : relancer plus tard")]
    alertes = controler_sans_itineraire(sans_itineraire, communes)
    if any(a.bloquante for a in alertes):
        return [], rapport, alertes

    plafond = T if plafond is None else plafond
    maintenant = datetime.now(UTC)
    paires: list[tuple[str, str, int]] = [(c, c, 0) for c in sorted(codes)]
    cache = settings.shared_cache
    lues: set[tuple[str, str]] = set()
    with SharedRouteCache(cache.path, cache.seed_sqlite_path, max_age_years=cache.max_age_years,
                          extra_paths=cache.region_paths()) as journal:
        for (origine, destination), trajet in journal.rows.items():
            if origine == destination or origine not in codes or destination not in codes:
                continue
            if not trajet.fresh(maintenant, journal.max_age_years):
                continue
            lues.add((origine, destination))
            minutes = math.ceil(trajet.minutes)
            if minutes <= plafond:
                paires.append((origine, destination, minutes))
    paires.extend((o, d, m) for (o, d), m in page.items() if (o, d) not in lues and m <= min(plafond, PAGE_MINUTES_MAX))
    paires.sort()
    return paires, rapport, alertes


def _ecrire_csv(chemin: Path, colonnes: list[str], lignes: list[list[object]]) -> None:
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with chemin.open("w", encoding="utf-8", newline="") as fichier:
        writer = csv.writer(fichier, lineterminator="\n")
        writer.writerow(colonnes)
        writer.writerows(lignes)


def ecrire_entrees_optimiseur(
    calcul: Path, communes: list[CommuneEnrichie], paires: list[tuple[str, str, int]]
) -> tuple[Path, Path]:
    chemin_communes = calcul / "communes_clean.csv"
    chemin_trajets = calcul / "trajets_utilises.csv"
    _ecrire_csv(
        chemin_communes,
        COLONNES_COMMUNES_OPTIMISEUR,
        [
            [c.code_commune, c.nom_commune, c.categorie, c.territoire_EAR, c.population,
             "" if c.logements is None else c.logements, c.latitude, c.longitude]
            for c in communes
        ],
    )
    _ecrire_csv(chemin_trajets, COLONNES_TRAJETS_OPTIMISEUR, [list(p) for p in paires])
    return chemin_communes, chemin_trajets


def lire_config_reference(racine: Path) -> dict:
    import yaml

    source = racine / "code" / "optimiseur" / "config" / "config_ear2027.yaml"
    return yaml.safe_load(source.read_text(encoding="utf-8"))


def ecrire_config(
    racine: Path, calcul: Path, parametres: Parametres, chemin_communes: Path,
    chemin_trajets: Path, temps_limite: int | None,
) -> Path:
    """Copie la configuration de reference avec les valeurs de la campagne (chemins absolus)."""

    import yaml

    config = lire_config_reference(racine)
    config["metadata"]["name"] = f"campagne_{calcul.name}"
    config["inputs"]["communes_path"] = str(chemin_communes.resolve())
    config["inputs"]["travel_times_path"] = str(chemin_trajets.resolve())
    config["inputs"]["compatibility_path"] = None
    config["parameters"]["T"] = parametres.T
    config["parameters"]["Q"] = parametres.Q
    config["parameters"]["L"] = parametres.L
    config["parameters"]["formation_budgets"] = {"B": parametres.B, "f": parametres.f, "k": parametres.k}
    if parametres.lieux_imposes:
        config["parameters"]["lieux_imposes"] = [{"code": l.code, "type": l.type} for l in parametres.lieux_imposes]
    if temps_limite is not None:
        config["solver"]["time_limit_seconds"] = temps_limite
        budget = config["relaxation"].get("total_time_limit_seconds")
        if budget is not None:  # une durée demandée plus longue que le budget total l'emporte
            config["relaxation"]["total_time_limit_seconds"] = max(budget, temps_limite)
    config["exports"]["output_dir"] = str((calcul / "optimiseur").resolve())
    chemin = calcul / "config_utilisee.yaml"
    chemin.write_text(yaml.safe_dump(config, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return chemin


def ecrire_parametres(chemin: Path, annee: int | str, parametres: Parametres, fichier: str) -> None:
    import yaml

    lignes = [f"# {LIBELLES['annee']}", f"annee: {annee}", f"fichier: {fichier}"]
    for cle in ("T", "Q", "L", "f", "k", "B"):
        lignes.append(f"# {LIBELLES[cle]}")
        lignes.append(f"{cle}: {getattr(parametres, cle)}")
    lieux = ", ".join(f'"{lieu}"' for lieu in parametres.lieux_imposes)
    lignes += [f"# {LIBELLES['lieux_imposes']}", f"lieux_imposes: [{lieux}]"]
    remarque = yaml.safe_dump({"remarque": parametres.remarque}, allow_unicode=True, width=math.inf).rstrip("\n")
    lignes += [f"# {LIBELLES['remarque']}", remarque]
    chemin.write_text("\n".join(lignes) + "\n", encoding="utf-8")


def optimiser(racine: Path, config: Path, calcul: Path) -> int:
    """CP-SAT avec assouplissements (``solve-relaxed --export --map``)."""

    commande = [sys.executable, "-m", "cc_formation_optimizer", "solve-relaxed", "--config", str(config),
                "--export", "--map", "--output-dir", str((calcul / "optimiseur").resolve())]
    with (calcul / "optimiseur.log").open("w", encoding="utf-8") as log:
        return subprocess.call(commande, cwd=racine / "code" / "optimiseur", stdout=log, stderr=subprocess.STDOUT)


NOMS_REGLES = {
    "parameters.T": LIBELLES["T"],
    "parameters.Q": LIBELLES["Q"],
    "parameters.L": LIBELLES["L"],
    "parameters.formation_budgets.f": LIBELLES["f"],
    "parameters.formation_budgets.k": LIBELLES["k"],
}


def lire_assouplissements(calcul: Path) -> tuple[bool | None, list[str]]:
    """(solution trouvée, règles assouplies en clair) d'après le journal de l'optimiseur.

    ``None`` si le journal manque : l'optimiseur s'est arrêté avant la fin.
    """

    chemin = calcul / "optimiseur" / "reports" / "journal_assouplissements.json"
    if not chemin.exists():
        return None, []
    retenue = next((t for t in json.loads(chemin.read_text(encoding="utf-8")) if t["is_solution_accepted"]), None)
    if retenue is None:
        return False, []
    regles = [f"{NOMS_REGLES[c['parameter']]} : {c['new_value']} au lieu de {c['old_value']}"
              for c in retenue["parameter_changes"] if c["parameter"] in NOMS_REGLES]
    if retenue["parameter_changes"] and not regles:
        regles = ["coûts internes (mixité ou taille des lieux) ajustés ; vos cinq règles sont respectées"]
    return True, regles


IMPOSSIBLE = "Aucune répartition ne respecte les règles, même légèrement assouplies."
TEMPS_INSUFFISANT = ("Le temps de calcul n'a pas suffi pour trouver une répartition. "
                     "Cela ne prouve pas que les règles sont impossibles.")
TEMPS_INSUFFISANT_ASSOUPLI = ("Aucune répartition ne respecte les règles demandées, et le temps de calcul n'a pas suffi "
                              "pour en trouver une avec des règles légèrement assouplies.")
ARRET_ANORMAL = "Le calcul s'est arrêté avant de produire tous les résultats (voir calcul/optimiseur.log)."


def motif_sans_solution(calcul: Path) -> str:
    """Pourquoi aucune solution : impossibilité prouvée, temps insuffisant ou erreur.

    L'optimiseur ne continue qu'après une impossibilité prouvée : le statut de la
    dernière tentative dit donc pourquoi il s'est arrêté.
    """

    chemin = calcul / "optimiseur" / "reports" / "journal_assouplissements.json"
    tentatives = json.loads(chemin.read_text(encoding="utf-8"))
    statut = tentatives[-1]["solver_status"]
    if statut == "INFEASIBLE":
        return IMPOSSIBLE
    if statut in ("UNKNOWN", "NOT_RUN"):
        return TEMPS_INSUFFISANT if len(tentatives) == 1 else TEMPS_INSUFFISANT_ASSOUPLI
    return ARRET_ANORMAL


def ranger_resultats(
    calcul: Path, resultats: Path, annee: int | str, lieux: list[LieuImpose], assouplies: list[str]
) -> list[str]:
    """Écrit le classeur métier, copie carte et rapport sous des noms metier ; renvoie les absents."""

    sortie = calcul / "optimiseur"
    correspondance = {
        sortie / "maps" / "solution_map.html": f"carte_{etiquette(annee)}.html",
        sortie / "reports" / "rapport_solution.md": f"rapport_{etiquette(annee)}.md",
    }
    resultats.mkdir(parents=True, exist_ok=True)
    absents = []
    for source, nom in correspondance.items():
        if source.exists():
            shutil.copy2(source, resultats / nom)
        else:
            absents.append(nom)
    classeur = f"repartition_{etiquette(annee)}.xlsx"
    if (sortie / "solutions" / "sessions.csv").exists():
        titre = "Formations des coordonnateurs communaux : " + ("essai" if annee == ESSAI else f"EAR {annee}")
        ecrire_classeur(sortie, resultats / classeur, titre, lieux, assouplies)
    else:
        absents.insert(0, classeur)
    return absents


def ecrire_journal(dossier: Path, lignes: list[str]) -> None:
    chemin = dossier / "journal.md"
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with chemin.open("a", encoding="utf-8") as fichier:
        fichier.write("\n".join(lignes) + "\n\n")


def _relatif(chemin: Path, racine: Path) -> str:
    try:
        return str(chemin.resolve().relative_to(racine.resolve()))
    except ValueError:
        return str(chemin)


def _version_code(racine: Path) -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=racine, text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        return "inconnue"


def lancer_campagne(
    fichier: Path,
    annee: int | str,
    parametres: Parametres,
    racine: Path,
    *,
    hors_ligne: bool = False,
    sans_optimisation: bool = False,
    temps_limite: int | None = None,
    campagnes: Path | None = None,
    afficher=print,
) -> int:
    """Lance une campagne complete ; renvoie 0 si tout s'est bien passe."""

    debut = time.monotonic()
    dossier = dossier_campagne(campagnes or racine / "campagnes", annee)
    entree, calcul = dossier / "entree", dossier / "calcul"
    journal = [f"## {datetime.now().strftime('%d/%m/%Y %H:%M')} — {'essai (sans historique)' if annee == ESSAI else f'campagne {annee}'}",
               f"- Dossier : `{_relatif(dossier, racine)}`", f"- Version du code : {_version_code(racine)}"]

    def arreter(motif: str, anomalies: list[Anomalie]) -> int:
        afficher(f"\n{motif}")
        for anomalie in anomalies:
            afficher(f"  - {anomalie}")
        journal.append(f"- Statut : **arrêt** ({motif})")
        journal.extend(f"  - {a}" for a in anomalies)
        ecrire_journal(dossier, journal)
        return 1

    erreurs_parametres = parametres.controler()
    if erreurs_parametres:
        return arreter("Paramètres refusés.", erreurs_parametres)

    afficher(f"{'Essai' if annee == ESSAI else f'Campagne {annee}'} → {dossier}")
    bilan = controler_et_enrichir(
        fichier, annee, racine / "campagnes" / "referentiel" / "communes_geo.csv", hors_ligne=hors_ligne
    )
    entree.mkdir(parents=True, exist_ok=True)
    shutil.copy2(fichier, entree / bilan.nom_attendu)
    ecrire_parametres(entree / "parametres.yaml", annee, parametres, bilan.nom_attendu)
    for alerte in (a for a in bilan.anomalies if not a.bloquante):
        afficher(f"  alerte : {alerte}")
    if bilan.erreurs:
        return arreter("Fichier des communes refusé, lignes à corriger :", bilan.erreurs)
    ecrire_communes_enrichies(calcul / "communes_enrichies.csv", bilan.communes)
    pc = sum(c.categorie == "PC" for c in bilan.communes)
    afficher(f"1/3 Fichier accepté : {len(bilan.communes)} communes ({pc} PC, {len(bilan.communes) - pc} TPC)")
    journal.append(f"- Communes : {len(bilan.communes)} ({pc} PC, {len(bilan.communes) - pc} TPC)")

    reference = lire_config_reference(racine)
    regles = reference["parameters"]
    lieux = parametres.lieux_imposes
    if lieux:
        anomalies = controler_lieux(lieux, bilan.communes, regles, parametres.f, parametres.k)
        if anomalies:
            return arreter("Lieux imposés impossibles.", anomalies)
        noms = {c.code_commune: c.nom_commune for c in bilan.communes}
        texte = ", ".join(noms[l.code] + (f" ({l.type})" if l.type else "") for l in lieux)
        afficher(f"Lieux imposés : {texte}")
        journal.append(f"- Lieux imposés : {texte}")

    plafond = plafond_trajets(parametres.T, reference.get("relaxation", {}))
    paires, rapport, anomalies = trajets_depuis_cache(
        bilan.communes, racine, parametres.T, hors_ligne=hors_ligne, plafond=plafond)
    if any(a.bloquante for a in anomalies):
        return arreter("Temps de trajet incomplets.", anomalies)
    for alerte in anomalies:
        afficher(f"  alerte : {alerte}")
        journal.append(f"- Alerte : {alerte}")
    calcules = rapport.get("computed", 0)
    s = "s" if calcules > 1 else ""
    afficher(f"2/3 Temps de trajet prêts ({calcules} nouveau{'x' if s else ''} trajet{s} demandé{s} à l'IGN)")
    utiles = sum(minutes <= parametres.T for *_, minutes in paires)
    journal.append(f"- Trajets : {utiles} paires à {parametres.T} min au plus ({len(paires)} jusqu'à {plafond} min, "
                   f"en cas d'assouplissement), {calcules} calculés à l'IGN")
    if lieux:
        anomalies = controler_portee(lieux, bilan.communes, paires, regles, parametres.T, parametres.L)
        if anomalies:
            return arreter("Lieux imposés impossibles.", anomalies)
    chemin_communes, chemin_trajets = ecrire_entrees_optimiseur(calcul, bilan.communes, paires)
    config = ecrire_config(racine, calcul, parametres, chemin_communes, chemin_trajets, temps_limite)

    if sans_optimisation:
        afficher("3/3 Optimisation non lancée (--sans-optimisation).")
        journal.append("- Statut : préparé, optimisation non lancée")
        ecrire_journal(dossier, journal)
        return 0

    minutes = max(1, round((temps_limite or reference["solver"]["time_limit_seconds"]) / 60))
    afficher(f"3/3 Recherche de la meilleure répartition (environ {minutes} minute{'s' if minutes > 1 else ''})…")
    code_retour = optimiser(racine, config, calcul)
    duree = round((time.monotonic() - debut) / 60, 1)
    journal.append(f"- Durée : {duree} min")
    trouvee, assouplies = lire_assouplissements(calcul)
    absents = ranger_resultats(calcul, dossier / "resultats", annee, lieux, assouplies)
    if trouvee is False:
        motif = motif_sans_solution(calcul)
        if motif == ARRET_ANORMAL:
            return arreter(motif, [])
        return arreter(motif,
                       [Anomalie("essayer plus de sessions, un trajet maximal plus long ou un minimum "
                                 "de coordonnateurs par session plus bas"
                                 + (", ou moins de lieux imposés" if lieux else ""))])
    if code_retour != 0 or absents:
        return arreter(ARRET_ANORMAL,
                       [Anomalie(f"fichier absent : {nom}") for nom in absents])
    if assouplies:
        afficher("Attention : règles impossibles à respecter telles quelles, le calcul les a assouplies :")
        for regle in assouplies:
            afficher(f"  - {regle}")
        journal.append("- Règles assouplies : " + " ; ".join(assouplies))
    journal.append("- Statut : **terminé**")
    ecrire_journal(dossier, journal)
    afficher(f"Terminé. Commencez par la feuille « Résumé » de l'Excel. Résultats : {dossier / 'resultats'}")
    return 0
