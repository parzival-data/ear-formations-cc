"""Lecture et controle du fichier des communes d'une campagne (D-024).

Le coeur (``controler_tableau``) ne depend que de la bibliotheque standard : il
recoit des en-tetes et des lignes deja lues, d'ou qu'elles viennent (CSV,
tableur, ou page web). Seule la lecture des fichiers ``.ods`` / ``.xlsx``
importe pandas, a la demande.
"""

from __future__ import annotations

import csv
import io
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

EXTENSIONS_ACCEPTEES = (".ods", ".xlsx", ".csv")
CATEGORIES = ("PC", "TPC")

# Colonnes reconnues : nom interne -> prefixes d'en-tete normalises.
# Un prefixe accepte « Territoire EAR 2027 » ou « Population 2023 ».
COLONNES_OBLIGATOIRES: dict[str, tuple[str, ...]] = {
    "code_commune": ("code_commune", "code_insee", "insee", "code"),
    "categorie": ("categorie", "categ", "type_commune", "type"),
    "territoire_EAR": ("territoire_ear", "territoire"),
}
COLONNES_FACULTATIVES: dict[str, tuple[str, ...]] = {
    "nom_commune": ("nom_commune", "commune", "nom"),
    "population": ("population", "pop"),
    "logements": ("logements", "logement"),
}

ESSAI = "essai"
"""Année « Essai » : contrôle et calcul sans historique (rien dans ``campagnes/earAAAA``)."""

_RE_CODE = re.compile(r"^(\d{5}|2[AB]\d{3})$")
_RE_ANNEE_NOM = re.compile(r"(?<!\d)(20\d{2})(?!\d)")


@dataclass(frozen=True)
class Anomalie:
    """Probleme trouve dans le fichier.

    Attributes
    ----------
    message : str
        Message en langage metier, pret a afficher.
    ligne : int | None
        Numero de ligne dans le tableur (en-tete = ligne 1), si applicable.
    bloquante : bool
        Vrai si le calcul ne peut pas continuer.
    """

    message: str
    ligne: int | None = None
    bloquante: bool = True

    def __str__(self) -> str:
        prefixe = f"Ligne {self.ligne} : " if self.ligne is not None else ""
        return prefixe + self.message


@dataclass(frozen=True)
class CommuneLue:
    """Commune lue et controlee, avant enrichissement."""

    ligne: int
    code_commune: str
    categorie: str
    territoire_EAR: str
    nom_commune: str | None = None
    population: int | None = None
    logements: int | None = None
    autres: dict[str, str] = field(default_factory=dict)


@dataclass
class ResultatControle:
    """Resultat de la lecture et du controle d'un fichier de communes."""

    communes: list[CommuneLue] = field(default_factory=list)
    anomalies: list[Anomalie] = field(default_factory=list)
    colonnes: dict[str, str] = field(default_factory=dict)

    @property
    def erreurs(self) -> list[Anomalie]:
        return [a for a in self.anomalies if a.bloquante]

    @property
    def alertes(self) -> list[Anomalie]:
        return [a for a in self.anomalies if not a.bloquante]

    @property
    def valide(self) -> bool:
        return not self.erreurs


def normaliser_entete(valeur: object) -> str:
    """Met un en-tete en minuscules ASCII, mots separes par ``_``."""

    texte = "" if valeur is None else str(valeur)
    texte = unicodedata.normalize("NFKD", texte).encode("ascii", "ignore").decode("ascii")
    texte = re.sub(r"[^a-z0-9]+", "_", texte.strip().lower())
    return texte.strip("_")


def detecter_colonnes(entetes: list[str]) -> tuple[dict[str, int], list[Anomalie]]:
    """Associe chaque colonne connue a son indice dans le fichier.

    La correspondance exacte passe avant le prefixe, pour que « Code commune »
    ne soit pas pris pour la colonne « Commune ».
    """

    normalises = [normaliser_entete(e) for e in entetes]
    trouves: dict[str, int] = {}
    pris: set[int] = set()
    anomalies: list[Anomalie] = []

    def chercher(prefixes: tuple[str, ...]) -> int | None:
        for exact in (True, False):
            for prefixe in prefixes:
                for i, nom in enumerate(normalises):
                    if i in pris or not nom:
                        continue
                    if (nom == prefixe) if exact else nom.startswith(prefixe + "_"):
                        return i
        return None

    for cle, prefixes in (COLONNES_OBLIGATOIRES | COLONNES_FACULTATIVES).items():
        indice = chercher(prefixes)
        if indice is not None:
            trouves[cle] = indice
            pris.add(indice)

    for cle, libelle in (
        ("code_commune", "Code commune"),
        ("categorie", "Catégorie"),
        ("territoire_EAR", "Territoire EAR"),
    ):
        if cle not in trouves:
            anomalies.append(
                Anomalie(f"colonne « {libelle} » introuvable (en-têtes lus : {', '.join(entetes)})")
            )
    return trouves, anomalies


def normaliser_code(valeur: object) -> tuple[str, str | None]:
    """Nettoie un code commune ; renvoie (code, alerte eventuelle).

    Un code numerique a 4 chiffres (zero initial perdu par le tableur) est
    complete par un 0 avec une alerte.
    """

    texte = "" if valeur is None else str(valeur).strip().upper()
    if texte.endswith(".0") and texte[:-2].isdigit():
        texte = texte[:-2]
    texte = re.sub(r"\s+", "", texte)
    if len(texte) == 4 and texte.isdigit():
        return "0" + texte, f"code {texte} complété en 0{texte} (zéro initial perdu par le tableur)"
    return texte, None


def _entier(valeur: str) -> int | None:
    texte = re.sub(r"[\s  ]", "", valeur)
    if texte.endswith(".0"):
        texte = texte[:-2]
    if not texte:
        return None
    if not texte.isdigit():
        raise ValueError(texte)
    return int(texte)


def controler_tableau(entetes: list[str], lignes: list[list[object]]) -> ResultatControle:
    """Controle les lignes d'un fichier de communes deja lu.

    Parameters
    ----------
    entetes : list[str]
        En-tetes de la premiere ligne.
    lignes : list[list[object]]
        Lignes de donnees, dans l'ordre du fichier (ligne 2 du tableur en premier).

    Returns
    -------
    ResultatControle
        Communes valides et anomalies, toutes collectees (pas d'arret a la premiere).
    """

    resultat = ResultatControle()
    indices, anomalies = detecter_colonnes([str(e) for e in entetes])
    resultat.anomalies.extend(anomalies)
    resultat.colonnes = {cle: str(entetes[i]) for cle, i in indices.items()}
    if anomalies:
        return resultat

    connus = set(indices.values())
    autres_colonnes = [(i, str(e)) for i, e in enumerate(entetes) if i not in connus and str(e).strip()]
    deja_vus: dict[str, int] = {}

    for position, brute in enumerate(lignes):
        ligne = position + 2
        cellules = ["" if v is None else str(v).strip() for v in brute]
        if not any(cellules):
            continue

        def cellule(cle: str) -> str:
            i = indices.get(cle)
            return cellules[i] if i is not None and i < len(cellules) else ""

        erreurs_ligne = False
        code, alerte_code = normaliser_code(cellule("code_commune"))
        if alerte_code:
            resultat.anomalies.append(Anomalie(alerte_code, ligne, bloquante=False))
        if not code:
            resultat.anomalies.append(Anomalie("code commune vide", ligne))
            erreurs_ligne = True
        elif not _RE_CODE.match(code):
            resultat.anomalies.append(
                Anomalie(f"code commune « {code} » invalide (5 caractères attendus, ex. 01001 ou 2A004)", ligne)
            )
            erreurs_ligne = True
        elif code in deja_vus:
            resultat.anomalies.append(
                Anomalie(f"code {code} en double (déjà présent ligne {deja_vus[code]})", ligne)
            )
            erreurs_ligne = True
        else:
            deja_vus[code] = ligne

        categorie = cellule("categorie").upper().replace(" ", "")
        if categorie not in CATEGORIES:
            valeur = cellule("categorie") or "vide"
            resultat.anomalies.append(Anomalie(f"catégorie « {valeur} » non reconnue (PC ou TPC attendu)", ligne))
            erreurs_ligne = True

        territoire = cellule("territoire_EAR")
        if not territoire:
            resultat.anomalies.append(Anomalie("territoire EAR vide", ligne))
            erreurs_ligne = True

        population = logements = None
        for cle, libelle in (("population", "population"), ("logements", "nombre de logements")):
            try:
                valeur_entiere = _entier(cellule(cle))
            except ValueError:
                resultat.anomalies.append(
                    Anomalie(f"{libelle} « {cellule(cle)} » n'est pas un nombre entier", ligne)
                )
                erreurs_ligne = True
                continue
            if cle == "population":
                population = valeur_entiere
            else:
                logements = valeur_entiere

        if erreurs_ligne:
            continue
        resultat.communes.append(
            CommuneLue(
                ligne=ligne,
                code_commune=code,
                categorie=categorie,
                territoire_EAR=territoire,
                nom_commune=cellule("nom_commune") or None,
                population=population,
                logements=logements,
                autres={nom: cellules[i] for i, nom in autres_colonnes if i < len(cellules)},
            )
        )

    if not resultat.communes and not resultat.erreurs:
        resultat.anomalies.append(Anomalie("aucune commune dans le fichier"))
    return resultat


def lire_csv_texte(texte: str) -> tuple[list[str], list[list[object]]]:
    """Lit un CSV (separateur ``;`` ou ``,`` detecte) depuis du texte."""

    texte = texte.lstrip("﻿")
    premiere = texte.splitlines()[0] if texte else ""
    separateur = ";" if premiere.count(";") >= premiere.count(",") else ","
    lecteur = csv.reader(io.StringIO(texte), delimiter=separateur)
    lignes = [list(l) for l in lecteur]
    if not lignes:
        return [], []
    return lignes[0], lignes[1:]


def lire_tableau(chemin: Path) -> tuple[list[str], list[list[object]]]:
    """Lit la premiere feuille d'un fichier ``.csv``, ``.ods`` ou ``.xlsx``.

    Toutes les cellules sont lues comme du texte, pour garder les zeros
    initiaux des codes communes.
    """

    suffixe = chemin.suffix.lower()
    if suffixe not in EXTENSIONS_ACCEPTEES:
        raise ValueError(
            f"format « {suffixe or 'sans extension'} » non accepté : .ods, .xlsx ou .csv attendu"
        )
    if suffixe == ".csv":
        brut = chemin.read_bytes()
        for encodage in ("utf-8-sig", "cp1252"):
            try:
                return lire_csv_texte(brut.decode(encodage))
            except UnicodeDecodeError:
                continue
        raise ValueError("encodage du CSV non reconnu (UTF-8 attendu)")

    import pandas as pd  # import tardif : seul cas qui en a besoin

    moteur = "odf" if suffixe == ".ods" else "openpyxl"
    tableau = pd.read_excel(chemin, engine=moteur, dtype=str, sheet_name=0, keep_default_na=False)
    return [str(c) for c in tableau.columns], tableau.values.tolist()


def controler_fichier(chemin: Path) -> ResultatControle:
    """Lit puis controle un fichier de communes."""

    try:
        entetes, lignes = lire_tableau(chemin)
    except (ValueError, OSError) as exc:
        return ResultatControle(anomalies=[Anomalie(f"fichier illisible : {exc}")])
    return controler_tableau(entetes, lignes)


def verifier_nom_fichier(nom: str, annee: int | str) -> tuple[str, Anomalie | None]:
    """Verifie le nom du fichier par rapport a l'annee de la campagne.

    Returns
    -------
    tuple[str, Anomalie | None]
        Nom attendu (``communes_earAAAA.ext``) et anomalie : bloquante si le nom
        porte une autre annee, simple alerte s'il est seulement mal nomme.
    """

    suffixe = Path(nom).suffix.lower()
    if annee == ESSAI:
        return f"communes_essai{suffixe}", None
    attendu = f"communes_ear{annee}{suffixe}"
    if nom == attendu:
        return attendu, None
    annees = {int(a) for a in _RE_ANNEE_NOM.findall(Path(nom).stem)}
    if annees and annee not in annees:
        autre = ", ".join(str(a) for a in sorted(annees))
        return attendu, Anomalie(
            f"le fichier « {nom} » porte l'année {autre}, mais la campagne demandée est {annee}"
        )
    return attendu, Anomalie(f"fichier « {nom} » renommé en « {attendu} »", bloquante=False)
