"""Classeur Excel remis à l'équipe métier : trois feuilles, sans terme technique (D-026).

Construit à partir des CSV de l'optimiseur, qui restent la version détaillée
(``calcul/optimiseur/solutions/``), et des entrées du calcul rangées à côté :
``calcul/config_utilisee.yaml`` (règles demandées) et ``calcul/trajets_utilises.csv``.
"""

from __future__ import annotations

import csv
import json
from collections import Counter
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ear_campagne.lieux import LieuImpose

PART_TRAJET_LONG = 0.9  # même seuil que l'alerte de l'optimiseur (travel_close_ratio)
POPULATION_PETITE = 1000

COLONNES_SESSIONS = [
    ("N°", 6), ("Lieu de formation", 28), ("Code commune", 11), ("Territoire du lieu", 22), ("Session pour", 10),
    ("Coordonnateurs", 15), ("Places libres", 9), ("Communes rattachées", 12), ("Trajet moyen (min)", 11),
    ("Trajet le plus long (min)", 13), ("Communes par territoire", 40), ("Lieu imposé", 10), ("À vérifier", 60),
]
COLONNES_COMMUNES = [
    ("Session n°", 9), ("Lieu de formation", 28), ("Commune", 30), ("Code commune", 11), ("Catégorie", 10),
    ("Territoire EAR", 22), ("Territoire du lieu", 22), ("Population", 11), ("Coordonnateurs", 15), ("Trajet (min)", 9), ("À vérifier", 34),
]


def _lire(chemin: Path) -> list[dict[str, str]]:
    with chemin.open(encoding="utf-8", newline="") as fichier:
        return list(csv.DictReader(fichier))


def _moyenne_ponderee(membres: list[dict[str, str]]) -> float:
    total = sum(int(m["nombre_CC"]) for m in membres)
    return round(sum(int(m["nombre_CC"]) * int(m["temps_trajet_minutes"]) for m in membres) / total, 1) if total else 0


def _heure_de_paris() -> datetime:
    try:
        return datetime.now(ZoneInfo("Europe/Paris"))
    except ZoneInfoNotFoundError:  # Windows sans le paquet tzdata : heure de l'ordinateur
        return datetime.now()


def _seuil_interdit(population: int, type_session: str, regles: dict) -> int | None:
    """Population minimale du lieu si une session de ce type y est interdite, sinon ``None``.

    Une interdiction est un coût ``infinity`` dans les règles demandées. On ne lit pas le coût
    de la solution : un assouplissement (A-8) peut l'avoir abaissé.
    """

    couts = regles["eligibility_costs"]
    for bande in couts["population_bands"]:
        haut = bande["max"]
        if haut is not None and bande["min"] <= population <= haut and bande[f"e_{type_session}"] >= couts["infinity"]:
            return haut + 1
    return None


def _sans_autre_lieu(
    sessions: list[dict[str, str]], affectations: list[dict[str, str]], trajets: list[dict[str, str]], T: int
) -> Counter[str]:
    """Par session, nombre de communes qui n'ont aucun autre lieu ouvert et permis à ``T`` minutes au plus.

    Une commune PC ne peut pas aller en session TPC. Les places libres ne sont pas regardées.
    """

    types: dict[str, set[str]] = {}
    for s in sessions:
        types.setdefault(s["code_pivot"], set()).add(s["type_session"])
    accessibles: dict[str, set[str]] = {}
    for t in trajets:
        if t["code_commune_pivot"] in types and int(t["temps_minutes"]) <= T:
            accessibles.setdefault(t["code_commune_origine"], set()).add(t["code_commune_pivot"])
    for lieu in types:
        accessibles.setdefault(lieu, set()).add(lieu)
    seules: Counter[str] = Counter()
    for a in affectations:
        autres = accessibles.get(a["code_commune"], set()) - {a["code_pivot"]}
        if not any(a["categorie"] == "TPC" or "PC" in types[lieu] for lieu in autres):
            seules[a["id_session"]] += 1
    return seules


def preparer(sortie: Path, lieux: list[LieuImpose]) -> tuple[list[list], list[list], dict]:
    """Lignes des feuilles Sessions et Communes, et statistiques, depuis les sorties de l'optimiseur."""

    sessions = _lire(sortie / "solutions" / "sessions.csv")
    affectations = _lire(sortie / "solutions" / "communes_affectees.csv")
    stats = json.loads((sortie / "reports" / "statistiques_solution.json").read_text(encoding="utf-8"))
    import yaml

    regles = yaml.safe_load((sortie.parent / "config_utilisee.yaml").read_text(encoding="utf-8"))["parameters"]
    seules = _sans_autre_lieu(sessions, affectations, _lire(sortie.parent / "trajets_utilises.csv"), stats["T"])
    par_code = {a["code_commune"]: a for a in affectations}
    membres: dict[str, list[dict[str, str]]] = {}
    for a in affectations:
        membres.setdefault(a["id_session"], []).append(a)
    imposes = {lieu.code for lieu in lieux}

    sessions.sort(key=lambda s: (par_code[s["code_pivot"]]["territoire_EAR"], s["nom_pivot"], s["id_session"]))
    numero = {s["id_session"]: n for n, s in enumerate(sessions, start=1)}
    lignes_sessions, interdites = [], []

    def trajet_long(minutes: str) -> bool:
        return int(minutes) / stats["T"] >= PART_TRAJET_LONG

    for s in sessions:
        lieu, groupe = par_code[s["code_pivot"]], membres[s["id_session"]]
        remarques = []
        population = int(lieu["population"])
        seuil = _seuil_interdit(population, s["type_session"], regles)
        if seuil is not None:
            remarques.append(f"Règle non respectée : session {s['type_session']} dans une commune de moins de {seuil} habitants")
            interdites.append(s["nom_pivot"])
        elif population < POPULATION_PETITE:
            remarques.append(f"Petite commune ({population} habitants) : vérifier qu'une salle convient")
        if lieu["code_pivot"] != s["code_pivot"]:
            cause = (" : elle est PC, cette session est réservée aux TPC"
                     if lieu["categorie"] == "PC" and s["type_session"] == "TPC" else "")
            remarques.append(f"{s['nom_pivot']} va elle-même en formation à {lieu['nom_pivot']}{cause}")
        if nombre := seules[s["id_session"]]:
            remarques.append(f"Salle à réserver en premier : {nombre} commune{'s' if nombre > 1 else ''} sans autre lieu")
        loin = max(groupe, key=lambda m: int(m["temps_trajet_minutes"]))
        if trajet_long(loin["temps_trajet_minutes"]):
            remarques.append(f"Trajet long : {loin['temps_trajet_minutes']} min depuis {loin['nom_commune']}")
        territoires = Counter(m["territoire_EAR"] for m in groupe if m["territoire_EAR"])
        lignes_sessions.append([
            numero[s["id_session"]], s["nom_pivot"], s["code_pivot"], lieu["territoire_EAR"], s["type_session"],
            int(s["nombre_CC"]), int(s["places_restantes"]), len(groupe), _moyenne_ponderee(groupe),
            int(loin["temps_trajet_minutes"]), ", ".join(f"{t} ({n})" for t, n in territoires.most_common()),
            "oui" if s["code_pivot"] in imposes else "", " ; ".join(remarques),
        ])
    lignes_communes = [
        [numero[a["id_session"]], a["nom_pivot"], a["nom_commune"], a["code_commune"], a["categorie"],
         a["territoire_EAR"], par_code[a["code_pivot"]]["territoire_EAR"], int(a["population"]), int(a["nombre_CC"]), int(a["temps_trajet_minutes"]),
         "Trajet long" if trajet_long(a["temps_trajet_minutes"]) else ""]
        for a in sorted(affectations, key=lambda a: (numero[a["id_session"]], a["nom_commune"]))
    ]
    stats["trajet_moyen"] = _moyenne_ponderee(affectations)
    stats["lieux_interdits"] = interdites
    stats["noms_imposes"] = [
        par_code[lieu.code]["nom_commune"] + (f" (session {lieu.type})" if lieu.type else "") for lieu in lieux]
    return lignes_sessions, lignes_communes, stats


def _qualite(solveur: dict) -> str:
    ecart = solveur.get("ecart_relatif")
    if solveur.get("statut") == "OPTIMAL":
        return "Meilleur score possible avec ces règles (prouvé par le calcul)"
    if ecart is None or ecart > 1:
        return "Bonne répartition, sans garantie que ce soit la meilleure possible"
    return f"Score à {ecart * 100:.1f} % au plus du meilleur possible".replace(".", ",")


def _resume(stats: dict, titre: str, assouplies: list[str], a_verifier: int, quand: datetime) -> list[tuple[str, object]]:
    """Lignes (libellé, valeur) ; une valeur ``None`` marque un titre de partie."""

    lignes: list[tuple[str, object]] = [
        (titre, None),
        ("Version", f"Calcul du {quand:%d/%m/%Y} à {quand.hour} h {quand:%M}"),
        ("Sessions de formation", stats["sessions_ouvertes"]),
        ("   dont sessions pour les communes PC", stats["sessions_PC"]),
        ("   dont sessions pour les communes TPC", stats["sessions_TPC"]),
        ("Communes réparties", stats["nombre_communes_affectees"]),
        ("Coordonnateurs à former", stats["nombre_CC"]),
        ("Trajet moyen d'un coordonnateur (min)", stats["trajet_moyen"]),
        ("Trajet le plus long (min)", stats["temps_max_global"]),
        ("Sessions avec un point à vérifier", a_verifier),
        ("Qualité", _qualite(stats.get("solveur") or {})),
    ]
    if stats["lieux_interdits"]:
        lignes.append(("Règle non respectée", "Session dans une commune trop petite pour ce type de session : "
                                              + ", ".join(stats["lieux_interdits"])))
    lignes += [
        ("Règles appliquées", None),
        ("Trajet maximal (min)", stats["T"]),
        ("Coordonnateurs par session", f"{stats['L']} à {stats['Q']}"),
        ("Sessions PC au plus", stats["f"]),
        ("Sessions TPC au plus", stats["k"]),
        ("Lieux imposés", ", ".join(stats["noms_imposes"]) or "aucun"),
    ]
    if assouplies:
        lignes.append(("Règles assouplies : aucune répartition ne respectait celles demandées", None))
        lignes += [("", regle) for regle in assouplies]
    lignes += [
        ("Comment lire ce classeur", None),
        ("Feuille « Sessions »", "Une ligne par session : où, pour qui, combien de personnes."),
        ("Feuille « Communes »", "Une ligne par commune : sa session, son lieu de formation et son trajet. "
                                 "Filtrer sur le numéro de session donne la liste des communes à convoquer."),
        ("Session PC", "Accueille les communes PC, et des communes TPC s'il reste de la place."),
        ("Session TPC", "Réservée aux communes TPC."),
        ("Salle à réserver en premier", "Des communes de cette session n'ont aucun autre lieu ouvert à la distance permise : "
                                        "si la salle manque, elles restent sans formation."),
        ("Score", "Ce que le calcul cherche à réduire : les trajets des coordonnateurs, avec un coût ajouté pour les lieux "
                  "peu peuplés et pour les communes TPC placées en session PC. Ce n'est pas un écart en minutes."),
        ("Coordonnateurs", "1 par commune, 2 au-delà de 5 000 habitants."),
        ("Trajet", "Temps en voiture calculé par l'IGN, de mairie à mairie (à défaut, de centre à centre), sans trafic ni neige."),
    ]
    return lignes


def ecrire_classeur(sortie: Path, chemin: Path, titre: str, lieux: list[LieuImpose], assouplies: list[str]) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    sessions, communes, stats = preparer(sortie, lieux)
    quand = _heure_de_paris()
    bleu, clair = PatternFill("solid", fgColor="0F417A"), PatternFill("solid", fgColor="E8EEF6")
    orange = PatternFill("solid", fgColor="FFF1D6")
    trait = Border(bottom=Side(style="thin", color="D5DAE1"))
    classeur = Workbook()

    def ecrire(feuille, ligne: int, colonne: int, valeur):
        cellule = feuille.cell(ligne, colonne, valeur)
        if isinstance(valeur, str):
            cellule.data_type = "s"  # un texte commençant par « = » ne devient pas une formule
        cellule.alignment = Alignment(vertical="top", wrap_text=True, horizontal="left" if isinstance(valeur, str) else "center")
        return cellule

    resume = classeur.active
    resume.title = "Résumé"
    resume.column_dimensions["A"].width = 42
    resume.column_dimensions["B"].width = 74
    a_verifier = sum(bool(ligne[-1]) for ligne in sessions)
    for n, (libelle, valeur) in enumerate(_resume(stats, titre, assouplies, a_verifier, quand), start=1):
        cellule = ecrire(resume, n, 1, libelle)
        if valeur is None:
            resume.merge_cells(start_row=n, start_column=1, end_row=n, end_column=2)
            cellule.font = Font(name="Calibri", bold=True, size=16 if n == 1 else 12, color="0F417A")
            cellule.alignment = Alignment(vertical="bottom")
            resume.row_dimensions[n].height = 30
        else:
            ecrire(resume, n, 2, valeur).alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
            for colonne in (1, 2):
                resume.cell(n, colonne).border = trait

    def tableau(nom: str, colonnes: list[tuple[str, int]], lignes: list[list], alterner: int) -> None:
        """Tableau filtrable ; le fond change quand la colonne ``alterner`` change de valeur."""

        feuille = classeur.create_sheet(nom)
        for c, (entete, largeur) in enumerate(colonnes, start=1):
            cellule = ecrire(feuille, 1, c, entete)
            cellule.font, cellule.fill = Font(name="Calibri", bold=True, color="FFFFFF"), bleu
            cellule.alignment = Alignment(vertical="center", wrap_text=True)
            feuille.column_dimensions[get_column_letter(c)].width = largeur
        feuille.row_dimensions[1].height = 48
        fonce, precedent = False, None
        for n, ligne in enumerate(lignes, start=2):
            if precedent is not None and ligne[alterner] != precedent:
                fonce = not fonce
            precedent = ligne[alterner]
            for c, valeur in enumerate(ligne, start=1):
                cellule = ecrire(feuille, n, c, valeur if valeur != "" else None)
                cellule.border = trait
                if c == len(ligne) and valeur:
                    cellule.fill = orange
                elif fonce:
                    cellule.fill = clair
        feuille.freeze_panes = "C2" if nom == "Sessions" else "D2"
        feuille.auto_filter.ref = f"A1:{get_column_letter(len(colonnes))}{len(lignes) + 1}"
        feuille.print_title_rows = "1:1"

    tableau("Sessions", COLONNES_SESSIONS, sessions, 0)
    tableau("Communes", COLONNES_COMMUNES, communes, 0)
    for feuille in classeur:
        feuille.page_setup.orientation = "landscape"
        feuille.page_setup.paperSize = feuille.PAPERSIZE_A4
        feuille.sheet_properties.pageSetUpPr.fitToPage = True
        feuille.page_setup.fitToHeight = 1 if feuille is resume else 0
        feuille.oddFooter.center.text = "Page &P / &N"
    chemin.parent.mkdir(parents=True, exist_ok=True)
    classeur.save(chemin)
